from __future__ import annotations

import html
import io
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from dotenv import load_dotenv

from services.mandy.base import BaseAgent
from services.mandy.extractors.classification import extract_allocation_from_prose
from services.mandy.models import (
    ContactRecord,
    MandateEventRecord,
    PRIMARY_CONSULTANTS,
    SINGLE_SLEEVE_MANAGERS,
    classify_contact_role,
    match_known_firms,
)
from services.mandy.store import API_DIR
from services.mandy.utils import is_noisy_signal_headline

load_dotenv(API_DIR / ".env")


class _VisibleTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = False
        self.chunks: List[str] = []
        self.links: List[Tuple[str, str]] = []
        self._cur_href: Optional[str] = None
        self._cur_link_text: List[str] = []

    def handle_starttag(self, tag: str, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip = True
        elif t == "a":
            d = dict(attrs)
            self._cur_href = d.get("href")
            self._cur_link_text = []

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip = False
        elif t == "a" and self._cur_href:
            txt = " ".join(self._cur_link_text).strip()
            if txt or (self._cur_href or "").lower().endswith(".pdf"):
                self.links.append((txt or self._cur_href, self._cur_href))
            self._cur_href = None
            self._cur_link_text = []

    def handle_data(self, data: str):
        if self._skip:
            return
        s = data.strip()
        if not s:
            return
        self.chunks.append(s)
        if self._cur_href is not None:
            self._cur_link_text.append(s)


def extract_mandate_size_usd(text: str) -> Optional[float]:
    if not text:
        return None
    m = re.search(r"\$\s*([0-9]+(?:\.[0-9]+)?)\s*(billion|bn|b|million|mn|m)\b", text, re.I)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2).lower()
    if unit.startswith("b"):
        return num * 1_000_000_000.0
    if unit.startswith("m"):
        return num * 1_000_000.0
    return None


def parse_rss_date(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return raw[:10]


def classify_headline(headline: str, snippet: str = "") -> Tuple[str, float, List[str], Optional[float]]:
    if is_noisy_signal_headline(headline, snippet):
        return "news", 0.20, [], None
    text = f"{headline} {snippet}".strip()
    low = text.lower()
    entities = match_known_firms(text)
    size_usd = extract_mandate_size_usd(text)

    if re.search(
        r"\b(rfp|request for proposal|issues? (?:an? )?rfp|seeks? (?:an? )?(?:ocio|investment consultant|general consultant|manager)|launches? (?:an? )?(?:ocio|consultant|manager) search|in search of (?:an? )?ocio)\b",
        low,
    ):
        return "rfp", 0.92, entities, size_usd

    if re.search(r"\b(ocio firm|investment firm|asset manager|consulting firm)\b", low) and re.search(
        r"\b(president|ceo|chief executive|partner|board of directors)\b", low
    ):
        return "news", 0.60, entities, size_usd

    if (
        re.search(r"\b(replaces?|terminates?|drops?|parts? ways|ousts?|fires?|switches? from)\b", low)
        and (entities or any(k in low for k in ("ocio", "consultant", "manager", "advisor", "adviser")))
        and not re.search(r"\b(job blast|making moves)\b", low)
    ):
        return "termination", 0.88, entities, size_usd

    is_it_cio = bool(
        re.search(
            r"\b(chief information officer|healthcare it|orbie|cybersecurity|software|cloud|digital transformation|cio\.com|it news)\b",
            low,
        )
    )
    is_inv_cio = bool(re.search(r"\b(chief investment officer|head of investments|director of investments)\b", low)) or (
        bool(re.search(r"\bcio\b", low))
        and not is_it_cio
        and bool(
            re.search(
                r"\b(pension|endowment|foundation|retirement|investment|fund|ocio|asset|portfolio|trust|institutional)\b",
                low,
            )
        )
    )
    if is_inv_cio and re.search(
        r"\b(departs?|departing|steps? down|retires?|retiring|resigns?|leaves?|leaving|named|names|hires?|appoints?|appointed|joins?|taps?|promotes?)\b",
        low,
    ):
        return "cio_change", 0.90, entities, size_usd

    if re.search(r"\b(ocio|outsourced cio|outsourced chief investment|discretionary)\b", low) and re.search(
        r"\b(hires?|hired|selects?|selected|taps?|tapped|picks?|picked|awards?|mandates?|transitions? to|moves? to|retains?)\b",
        low,
    ):
        return "ocio_hire", 0.90, entities, size_usd

    if re.search(r"\b(investment consultant|general consultant|pension consultant|adviser|advisor)\b", low):
        if re.search(r"\b(hires?|hired|selects?|selected|taps?|retains?|retained|names?|picks?)\b", low):
            return "consultant_hire", 0.86, entities, size_usd
        if re.search(r"\b(review|mulls|considers|weighs|evaluat)\b", low):
            return "mandate_review", 0.80, entities, size_usd

    if entities and re.search(r"\b(hires?|hired|selects?|selected|commits?|allocates?|awards?|picks?|taps?|retains?)\b", low):
        if entities[0] in PRIMARY_CONSULTANTS and "manager" not in low:
            return "consultant_hire", 0.82, entities, size_usd
        return "manager_hire", 0.82, entities, size_usd

    if re.search(r"\b(ocio|outsourced cio)\b", low) and re.search(
        r"\b(review|considers?|mulls?|explores?|weighs?|evaluat|rfp|search)\b", low
    ):
        return "mandate_review", 0.80, entities, size_usd

    return "news", 0.55, entities, size_usd


def split_gnews_title(raw_title: str) -> Tuple[str, str]:
    if " - " in raw_title:
        parts = raw_title.rsplit(" - ", 1)
        return parts[0].strip(), parts[1].strip()
    return raw_title.strip(), "Google News"


def is_industry_survey_document(title: str, text: str, matched_firms: List[str]) -> bool:
    comb_low = f"{title} {text[:2500]}".lower()
    survey_markers = (
        "ocio survey",
        "ocio directory",
        "ocio providers",
        "annual ocio",
        "buyer's guide",
        "buyers guide",
        "top ocio",
        "largest ocio",
        "ocio market",
        "consultant directory",
        "ranking of ocio",
        "cio magazine",
    )
    if any(m in comb_low for m in survey_markers):
        return True
    competing_platforms = [f for f in matched_firms if f not in SINGLE_SLEEVE_MANAGERS]
    return len(competing_platforms) >= 4


class WebIntelAgent(BaseAgent):
    """
    Stage 2 Agent #6 — Public Web, Serper Google/PDF Discovery & Trade Press Scraper.
    Runs per-institution web/RSS/PDF enrichment concurrently with batch persistence.
    """

    agent_name = "WebIntelAgent"
    stage = "web_intel"

    MARKET_SWEEP_QUERIES = [
        'site:pionline.com ("OCIO" OR "outsourced CIO" OR "RFP" OR "investment consultant")',
        'site:pionline.com (endowment OR foundation OR hospital OR pension) (hires OR selects OR replaces OR RFP)',
        'site:ai-cio.com ("OCIO" OR "investment consultant" OR RFP OR "chief investment officer")',
        'site:institutionalinvestor.com ("OCIO" OR endowment OR foundation OR pension) (hires OR CIO OR RFP)',
        'site:fin-news.com ("OCIO" OR "investment consultant" OR RFP OR endowment OR pension)',
        'site:fundfire.com ("OCIO" OR endowment OR foundation OR pension OR insurance)',
        '("OCIO" OR "outsourced CIO") (endowment OR foundation OR hospital OR pension OR insurance) (hires OR selects OR RFP OR search)',
        '("insurance" OR "general account") ("OCIO" OR "asset manager") (hires OR selects OR mandate)',
    ]

    def __init__(self, store, http=None):
        super().__init__(store, http=http)
        self.serper_api_key = os.environ.get("SERPER_API_KEY", "").strip()

    def _serper_search(self, query: str, num: int = 6) -> List[Dict[str, Any]]:
        if not self.serper_api_key:
            return []
        try:
            resp = self.http.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": self.serper_api_key, "Content-Type": "application/json"},
                json={"q": query, "num": num, "gl": "us", "hl": "en"},
                timeout=15,
            )
            if resp.status_code != 200:
                return []
            return resp.json().get("organic") or []
        except Exception:
            return []

    def _extract_pdf_intel(self, pdf_url: str, max_bytes: int = 12_000_000, max_pages: int = 60) -> Dict[str, Any]:
        try:
            import logging
            from pypdf import PdfReader

            logging.getLogger("pypdf").setLevel(logging.ERROR)
        except ImportError:
            return {}

        try:
            resp = self.http.get(pdf_url, timeout=20, stream=True)
            if resp.status_code != 200:
                return {}
            chunks = []
            size = 0
            for ch in resp.iter_content(chunk_size=65536):
                if ch:
                    chunks.append(ch)
                    size += len(ch)
                    if size > max_bytes:
                        resp.close()
                        return {}
            pdf_bytes = b"".join(chunks)
            reader = PdfReader(io.BytesIO(pdf_bytes))
        except Exception:
            return {}

        relevant_pages: List[Tuple[int, str]] = []
        keywords = (
            "asset allocation", "target allocation", "investment consultant", "ocio",
            "outsourced cio", "investment manager", "investment policy", "external manager",
        )
        for idx, page in enumerate(reader.pages[:max_pages]):
            try:
                txt = page.extract_text() or ""
            except Exception:
                continue
            low = txt.lower()
            if any(k in low for k in keywords):
                relevant_pages.append((idx + 1, txt))
                if len(relevant_pages) >= 8:
                    break

        if not relevant_pages:
            return {}

        combined = "\n".join(t for _, t in relevant_pages)
        firms = match_known_firms(combined)
        if is_industry_survey_document(pdf_url, combined, firms):
            return {}
        alloc = extract_allocation_from_prose(combined)
        ocio_hit = None
        cons_hit = None
        for firm in firms:
            pat_ocio = re.compile(
                r"(?:ocio|outsourced\s+cio|discretionary).{0,120}"
                + re.escape(firm)
                + r"|"
                + re.escape(firm)
                + r".{0,120}(?:ocio|outsourced\s+cio|discretionary)",
                re.I,
            )
            pat_cons = re.compile(
                r"(?:investment\s+consultant|general\s+consultant|investment\s+advis).{0,120}"
                + re.escape(firm)
                + r"|"
                + re.escape(firm)
                + r".{0,120}(?:investment\s+consultant|general\s+consultant)",
                re.I,
            )
            if pat_ocio.search(combined) and not ocio_hit:
                ocio_hit = firm
            elif (pat_cons.search(combined) or firm in PRIMARY_CONSULTANTS) and not cons_hit:
                cons_hit = firm

        return {
            "pdf_url": pdf_url,
            "pages_matched": [p for p, _ in relevant_pages],
            "asset_allocation": alloc,
            "ocio": ocio_hit,
            "consultant": cons_hit,
            "firms": firms,
        }

    def _apply_pdf_intel_to_profile(
        self,
        prof: Dict[str, Any],
        managers: List[Dict[str, Any]],
        cits: List[Dict[str, Any]],
        pdf_info: Dict[str, Any],
        title: str,
        link: str,
        source_label: str,
    ) -> None:
        alloc_cur = prof.get("asset_allocation") or {}
        if pdf_info.get("asset_allocation") and (
            not alloc_cur
            or alloc_cur.get("pooled_funds_master_trust", 0) >= 60.0
            or "public_securities_990" in alloc_cur
        ):
            prof["asset_allocation"] = pdf_info["asset_allocation"]
            prof["allocation_as_of"] = "PDF"
            cits.append(
                {
                    "field": "asset_allocation_pdf",
                    "value": str(pdf_info["asset_allocation"]),
                    "source": f"PDF pp.{pdf_info['pages_matched'][:3]} ({title[:60]})",
                    "url": link,
                    "confidence": 0.88,
                }
            )
        if pdf_info.get("ocio") and not prof.get("current_ocio"):
            prof["current_ocio"] = pdf_info["ocio"]
            prof["ocio_source"] = f"{source_label} ({title[:60]})"
        if pdf_info.get("consultant") and not prof.get("investment_consultant"):
            prof["investment_consultant"] = pdf_info["consultant"]
            prof["consultant_source"] = f"{source_label} ({title[:60]})"
        for firm in pdf_info.get("firms") or []:
            if not any(m.get("name") == firm for m in managers):
                role = "consultant" if firm in PRIMARY_CONSULTANTS else "manager"
                managers.append(
                    {
                        "name": firm,
                        "raw_name": firm,
                        "role": role,
                        "service_desc": f"Extracted from PDF: {title[:90]}",
                        "fee_usd": None,
                        "source": source_label,
                    }
                )

    def _serper_enrich_profile(
        self,
        inst: Dict[str, Any],
        prof: Dict[str, Any],
        search_name: str,
        parse_pdfs: bool = True,
        *,
        custom_query: Optional[str] = None,
        deep_dive: bool = False,
    ) -> Tuple[List[Dict[str, Any]], int, bool]:
        if not self.serper_api_key:
            return [], 0, False

        seg = inst.get("segment")
        if seg == "insurance":
            q_sp = f'"{search_name}" ("investment manager" OR "asset manager" OR "OCIO" OR "Conning" OR "NEAM" OR "Wellington" OR "BlackRock" OR "Goldman Sachs" OR "PIMCO" OR "J.P. Morgan" OR "SLC Management")'
        else:
            q_sp = f'"{search_name}" ("OCIO" OR "outsourced CIO" OR "investment consultant" OR "Cambridge Associates" OR "Mercer" OR "NEPC" OR "Callan" OR "Meketa" OR "Russell Investments" OR "Aon" OR "WTW" OR "Agility" OR "Commonfund" OR "SEI" OR "J.P. Morgan" OR "RVK")'

        q_pdf = f'"{search_name}" filetype:pdf ("asset allocation" OR "investment policy" OR "investment consultant" OR "OCIO" OR "ACFR" OR "audited financial")'

        sp_results = self._serper_search(q_sp, num=8 if deep_dive else 6)
        pdf_results = self._serper_search(q_pdf, num=6 if deep_dive else 4)
        queries_used = 2

        if deep_dive:
            website = inst.get("website") or ""
            domain = urlparse(website).netloc.lower().lstrip("www.") if website else ""
            if domain:
                site_res = self._serper_search(
                    f'site:{domain} ("investment" OR "endowment" OR "pension" OR "OCIO" OR "consultant" OR "asset allocation" OR "IPS" OR filetype:pdf)',
                    num=6,
                )
                queries_used += 1
                for sr in site_res:
                    if (sr.get("link") or "").lower().endswith(".pdf"):
                        pdf_results.append(sr)
                    else:
                        sp_results.append(sr)
            if custom_query and custom_query.strip():
                cq_res = self._serper_search(f'"{search_name}" ({custom_query.strip()})', num=6)
                queries_used += 1
                for sr in cq_res:
                    if (sr.get("link") or "").lower().endswith(".pdf"):
                        pdf_results.append(sr)
                    else:
                        sp_results.append(sr)

        cits = list(prof.get("citations") or [])
        managers = list(prof.get("incumbent_managers") or [])
        events: List[Dict[str, Any]] = []
        dirty = False

        stop_words = {
            "foundation", "university", "college", "hospital", "health", "system",
            "pension", "retirement", "insurance", "company", "mutual", "trust",
            "fund", "plan", "state", "city", "county", "employees", "public", "medical", "center",
        }
        core_tokens = [w for w in re.findall(r"[a-zA-Z]{4,}", search_name.lower()) if w not in stop_words]

        def _relevant(text: str) -> bool:
            if not core_tokens:
                return True
            low = text.lower()
            return any(tok in low for tok in core_tokens[:3])

        for item in sp_results:
            title = (item.get("title") or "").strip()
            snippet = (item.get("snippet") or "").strip()
            link = (item.get("link") or "").strip()
            pub_date = (item.get("date") or "").strip() or None
            comb = f"{title} {snippet}"
            if not _relevant(comb):
                continue

            firms = match_known_firms(comb)
            if is_industry_survey_document(title, snippet, firms):
                continue
            ev_type, conf, _, size_usd = classify_headline(title, snippet)
            if ev_type != "news":
                events.append(
                    MandateEventRecord(
                        institution_id=inst["id"],
                        institution_name=inst["name"],
                        event_type=ev_type,
                        headline=title,
                        snippet=snippet[:400],
                        source_publication="Google / Serper",
                        source_url=link,
                        published_date=pub_date,
                        entities_mentioned=firms,
                        mandate_size_usd=size_usd,
                        confidence=conf,
                    ).to_row()
                )

            low = comb.lower()
            for firm in firms:
                is_ocio_ctx = bool(re.search(r"\b(ocio|outsourced cio|discretionary)\b", low))
                is_cons_ctx = bool(re.search(r"\b(investment consultant|general consultant|adviser|advisor)\b", low))
                if is_ocio_ctx and not prof.get("current_ocio") and firm not in SINGLE_SLEEVE_MANAGERS:
                    prof["current_ocio"] = firm
                    prof["ocio_source"] = f"Web Search ({title[:60]})"
                    cits.append({"field": "current_ocio", "value": firm, "source": title[:80], "url": link, "confidence": 0.82})
                    dirty = True
                elif (is_cons_ctx or firm in PRIMARY_CONSULTANTS) and not prof.get("investment_consultant"):
                    prof["investment_consultant"] = firm
                    prof["consultant_source"] = f"Web Search ({title[:60]})"
                    cits.append({"field": "investment_consultant", "value": firm, "source": title[:80], "url": link, "confidence": 0.80})
                    dirty = True
                if not any(m.get("name") == firm for m in managers):
                    role = "consultant" if firm in PRIMARY_CONSULTANTS else ("ocio" if is_ocio_ctx and firm not in SINGLE_SLEEVE_MANAGERS else "manager")
                    managers.append(
                        {
                            "name": firm,
                            "raw_name": firm,
                            "role": role,
                            "service_desc": snippet[:140],
                            "fee_usd": None,
                            "source": "Serper Web Discovery",
                        }
                    )
                    dirty = True

            if not prof.get("asset_allocation"):
                snip_alloc = extract_allocation_from_prose(snippet)
                if snip_alloc:
                    prof["asset_allocation"] = snip_alloc
                    prof["allocation_as_of"] = "Web"
                    cits.append({"field": "asset_allocation", "value": str(snip_alloc), "source": title[:80], "url": link, "confidence": 0.78})
                    dirty = True

        pdfs_parsed = 0
        max_pdfs = 4 if deep_dive else 2
        for item in pdf_results:
            title = (item.get("title") or "").strip()
            snippet = (item.get("snippet") or "").strip()
            link = (item.get("link") or "").strip()
            if not link or not _relevant(f"{title} {snippet} {link}"):
                continue

            cits.append(
                {
                    "field": "discovered_pdf",
                    "value": title[:100],
                    "source": "Serper PDF Discovery",
                    "url": link,
                    "confidence": 0.85,
                }
            )
            dirty = True

            if parse_pdfs and pdfs_parsed < max_pdfs and ".pdf" in link.lower():
                if is_industry_survey_document(title, snippet, match_known_firms(f"{title} {snippet}")):
                    continue
                pdf_info = self._extract_pdf_intel(link)
                if pdf_info:
                    pdfs_parsed += 1
                    self._apply_pdf_intel_to_profile(
                        prof, managers, cits, pdf_info, title, link, "Institutional PDF"
                    )

        if dirty:
            prof["incumbent_managers"] = managers
            prof["citations"] = cits
        return events, queries_used, dirty

    def _fetch_gnews_rss(self, query: str, max_items: int = 20) -> List[Dict[str, Any]]:
        url = "https://news.google.com/rss/search"
        params = {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"}
        try:
            resp = self.http.get(url, params=params, timeout=20)
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.text)
        except Exception:
            return []

        items: List[Dict[str, Any]] = []
        for it in root.findall(".//item")[:max_items]:
            raw_title = html.unescape(it.findtext("title") or "").strip()
            headline, pub = split_gnews_title(raw_title)
            src_el = it.find("source")
            if src_el is not None and src_el.text:
                pub = src_el.text.strip()
            link = (it.findtext("link") or "").strip()
            pub_date = parse_rss_date(it.findtext("pubDate"))
            desc_raw = html.unescape(it.findtext("description") or "")
            snippet = re.sub(r"<[^>]+>", " ", desc_raw)
            snippet = re.sub(r"\s+", " ", snippet).strip()[:400]
            if headline:
                items.append(
                    {
                        "headline": headline,
                        "publication": pub,
                        "url": link,
                        "published_date": pub_date,
                        "snippet": snippet,
                    }
                )
        return items

    def _scrape_institution_website(
        self,
        inst: Dict[str, Any],
        *,
        max_subpages: int = 3,
    ) -> Tuple[List[ContactRecord], List[str], Optional[str]]:
        website = inst.get("website")
        if not website:
            return [], [], None
        contacts: List[ContactRecord] = []
        firms_found: List[str] = []
        ips_url: Optional[str] = None

        try:
            resp = self.http.get(website, timeout=12)
            if resp.status_code != 200 or "text/html" not in (resp.headers.get("content-type") or "").lower():
                return [], [], None
            parser = _VisibleTextParser()
            parser.feed(resp.text[:250_000])
        except Exception:
            return [], [], None

        text = " ".join(parser.chunks)
        firms_found.extend(match_known_firms(text))
        site_domain = urlparse(website).netloc.lower().lstrip("www.")

        candidate_subpages: List[str] = []
        for link_txt, href in parser.links:
            lt = link_txt.lower()
            if any(
                k in lt
                for k in (
                    "investment", "endowment", "treasury", "finance committee",
                    "leadership", "annual report", "ips", "governance",
                )
            ) or href.lower().endswith(".pdf"):
                abs_href = urljoin(website, href)
                if abs_href.startswith("http"):
                    if abs_href.lower().endswith(".pdf") and any(
                        k in f"{lt} {abs_href.lower()}" for k in ("investment", "annual", "endowment", "ips", "financial")
                    ):
                        ips_url = ips_url or abs_href
                    elif len(candidate_subpages) < max_subpages and abs_href not in candidate_subpages and not abs_href.lower().endswith(".pdf"):
                        candidate_subpages.append(abs_href)

        for sub_url in candidate_subpages:
            try:
                r2 = self.http.get(sub_url, timeout=12)
                if r2.status_code != 200 or "text/html" not in (r2.headers.get("content-type") or "").lower():
                    continue
                p2 = _VisibleTextParser()
                p2.feed(r2.text[:250_000])
                sub_text = " ".join(p2.chunks)
                firms_found.extend(match_known_firms(sub_text))
                for _ltxt, lhref in p2.links:
                    if not ips_url and lhref.lower().endswith(".pdf") and any(
                        k in f"{_ltxt.lower()} {lhref.lower()}" for k in ("investment", "ips", "annual", "endowment")
                    ):
                        ips_url = urljoin(sub_url, lhref)

                emails = re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", sub_text)
                same_domain_emails = [e for e in emails if site_domain and site_domain in e.lower()]

                for m in re.finditer(
                    r"\b([A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z\-']+)\s*[,–\-|]\s*(Chief Investment Officer|VP of Investments|Vice President of Investments|Managing Director of Investments|Director of Investments|Treasurer|Chief Financial Officer)\b",
                    sub_text,
                ):
                    name, title = m.group(1).strip(), m.group(2).strip()
                    last_name = name.split()[-1].lower()
                    matched_email = next((e for e in same_domain_emails if last_name in e.lower()), None)
                    contacts.append(
                        ContactRecord(
                            institution_id=inst["id"],
                            full_name=name,
                            title=title,
                            role_category=classify_contact_role(title),
                            email=matched_email,
                            source_name="Institution Website",
                            source_url=sub_url,
                        )
                    )
            except Exception:
                continue

        return contacts, list(dict.fromkeys(firms_found)), ips_url

    def run_market_sweep(self, max_per_query: int = 25) -> Dict[str, Any]:
        events: List[Dict[str, Any]] = []
        seen_headlines = set()
        matched_inst_count = 0
        processed = 0

        fetched_batches: List[List[Dict[str, Any]]] = []
        with ThreadPoolExecutor(max_workers=min(4, len(self.MARKET_SWEEP_QUERIES))) as pool:
            futs = [pool.submit(self._fetch_gnews_rss, q, max_per_query) for q in self.MARKET_SWEEP_QUERIES]
            for fut in as_completed(futs):
                try:
                    fetched_batches.append(fut.result())
                except Exception:
                    continue

        for items in fetched_batches:
            for it in items:
                processed += 1
                hl = it["headline"]
                hl_key = hl.lower()
                if hl_key in seen_headlines:
                    continue
                seen_headlines.add(hl_key)

                ev_type, conf, entities, size_usd = classify_headline(hl, it["snippet"])
                if conf <= 0.25 or (ev_type == "news" and not entities):
                    continue

                inst_match = self.store.find_institution_by_name_match(f"{hl} {it['snippet']}")
                inst_id = inst_match["id"] if inst_match else None
                inst_name = inst_match["name"] if inst_match else None
                if inst_id:
                    matched_inst_count += 1

                ev = MandateEventRecord(
                    institution_id=inst_id,
                    institution_name=inst_name,
                    event_type=ev_type,
                    headline=hl,
                    snippet=it["snippet"],
                    source_publication=it["publication"],
                    source_url=it["url"],
                    published_date=it["published_date"],
                    entities_mentioned=entities,
                    mandate_size_usd=size_usd,
                    confidence=conf,
                )
                events.append(ev.to_row())

        upserted = self.store.upsert_events(events)
        by_type: Dict[str, int] = {}
        for e in events:
            t = e["event_type"]
            by_type[t] = by_type.get(t, 0) + 1
        return {
            "processed": processed,
            "upserted": upserted,
            "matched_to_registry": matched_inst_count,
            "by_event_type": by_type,
        }

    def _enrich_single_institution(
        self,
        inst: Dict[str, Any],
        prof: Dict[str, Any],
        *,
        scrape_websites: bool,
        use_serper: bool,
        parse_pdfs: bool,
        max_news_per_inst: int,
        deep_dive: bool = False,
        custom_query: Optional[str] = None,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], int]:
        name = inst["name"]
        search_name = re.sub(
            r"\b(Defined Benefit Pension Plan|Retirement System|Employees'? Retirement System)\b",
            "",
            name,
            flags=re.I,
        ).strip()
        if len(search_name) < 5:
            search_name = name

        prof_copy = dict(prof) if prof else {"institution_id": inst["id"]}
        events: List[Dict[str, Any]] = []
        contacts: List[Dict[str, Any]] = []
        queries_used = 0
        prof_dirty = False

        if use_serper and self.serper_api_key:
            s_events, q_cnt, s_dirty = self._serper_enrich_profile(
                inst,
                prof_copy,
                search_name,
                parse_pdfs=parse_pdfs,
                custom_query=custom_query,
                deep_dive=deep_dive,
            )
            events.extend(s_events)
            queries_used += q_cnt
            prof_dirty = prof_dirty or s_dirty

        seg = inst.get("segment")
        if seg == "insurance":
            terms = '("OCIO" OR "asset manager" OR "investment" OR "chief investment officer" OR "Conning" OR "NEAM" OR "Wellington" OR "BlackRock" OR "Goldman")'
        else:
            terms = '("OCIO" OR "investment consultant" OR "RFP" OR "chief investment officer" OR "CIO" OR "endowment" OR "pension" OR "mandate")'

        query = f'"{search_name}" {terms}'
        if deep_dive and custom_query and custom_query.strip():
            query = f'"{search_name}" ({custom_query.strip()} OR {terms})'
        items = self._fetch_gnews_rss(query, max_items=max_news_per_inst)
        stop_tokens = {
            "foundation", "university", "college", "hospital", "health", "system",
            "pension", "retirement", "insurance", "company", "mutual", "trust",
            "fund", "plan", "state", "city", "county",
        }
        core_tokens = [w for w in re.findall(r"[a-zA-Z]{4,}", search_name.lower()) if w not in stop_tokens]
        for it in items:
            hl = it["headline"]
            comb_low = f"{hl} {it['snippet']}".lower()
            if core_tokens and not any(tok in comb_low for tok in core_tokens[:3]):
                continue
            ev_type, conf, entities, size_usd = classify_headline(hl, it["snippet"])
            if conf <= 0.25 or (ev_type == "news" and not entities and not any(
                k in comb_low for k in ("ocio", "consultant", "rfp", "cio", "chief investment", "investment committee")
            )):
                continue
            events.append(
                MandateEventRecord(
                    institution_id=inst["id"],
                    institution_name=name,
                    event_type=ev_type,
                    headline=hl,
                    snippet=it["snippet"],
                    source_publication=it["publication"],
                    source_url=it["url"],
                    published_date=it["published_date"],
                    entities_mentioned=entities,
                    mandate_size_usd=size_usd,
                    confidence=conf,
                ).to_row()
            )

        if scrape_websites and inst.get("website"):
            web_contacts, web_firms, ips_url = self._scrape_institution_website(
                inst, max_subpages=6 if deep_dive else 3
            )
            contacts.extend([c.to_row() for c in web_contacts])
            cits = list(prof_copy.get("citations") or [])
            managers = list(prof_copy.get("incumbent_managers") or [])
            if ips_url:
                cits.append(
                    {
                        "field": "ips_or_annual_report",
                        "value": ips_url,
                        "source": "Institution Website",
                        "url": ips_url,
                        "confidence": 0.85,
                    }
                )
                prof_dirty = True
                if parse_pdfs:
                    pdf_info = self._extract_pdf_intel(ips_url)
                    if pdf_info:
                        self._apply_pdf_intel_to_profile(
                            prof_copy, managers, cits, pdf_info, "Website IPS / Annual Report", ips_url, "Website PDF"
                        )
            if web_firms:
                cits.append(
                    {
                        "field": "website_firm_mentions",
                        "value": ", ".join(web_firms),
                        "source": "Institution Website",
                        "url": inst["website"],
                        "confidence": 0.72,
                    }
                )
                for firm in web_firms:
                    if not any(m.get("name") == firm for m in managers):
                        role = "consultant" if firm in PRIMARY_CONSULTANTS else "manager"
                        managers.append(
                            {
                                "name": firm,
                                "raw_name": firm,
                                "role": role,
                                "service_desc": "Mentioned on institution investment/treasury page",
                                "fee_usd": None,
                                "source": "Institution Website",
                            }
                        )
                prof_dirty = True
            if prof_dirty:
                prof_copy["incumbent_managers"] = managers
                prof_copy["citations"] = cits

        return (prof_copy if prof_dirty else None), events, contacts, queries_used

    def run(
        self,
        mode: str = "institutions",
        institution_ids: Optional[List[str]] = None,
        segment: Optional[str] = None,
        limit: int = 20,
        scrape_websites: bool = True,
        use_serper: bool = True,
        parse_pdfs: bool = True,
        max_news_per_inst: int = 8,
        max_workers: int = 5,
        deep_dive: bool = False,
        custom_query: Optional[str] = None,
    ) -> Dict[str, Any]:
        if mode == "market_sweep":
            return self.run_market_sweep()

        if institution_ids:
            insts = self.store.get_institutions_by_ids(institution_ids)
        else:
            insts, _ = self.store.list_institutions(segment=segment, sort_by="aum_desc", limit=limit)

        if not insts:
            return {"processed": 0, "upserted": 0, "contacts_upserted": 0, "serper_queries_used": 0, "errors": []}

        profiles_map = self.store.get_profiles_map([i["id"] for i in insts])
        all_events: List[Dict[str, Any]] = []
        all_contacts: List[Dict[str, Any]] = []
        dirty_profiles: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        serper_queries = 0

        worker_count = max(1, min(max_workers, len(insts)))
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futs = {
                pool.submit(
                    self._enrich_single_institution,
                    inst,
                    profiles_map.get(inst["id"], {}),
                    scrape_websites=scrape_websites,
                    use_serper=use_serper,
                    parse_pdfs=parse_pdfs,
                    max_news_per_inst=15 if deep_dive else max_news_per_inst,
                    deep_dive=deep_dive,
                    custom_query=custom_query,
                ): inst
                for inst in insts
            }
            for fut in as_completed(futs):
                inst = futs[fut]
                try:
                    updated_prof, evs, cts, q_cnt = fut.result()
                    if updated_prof is not None:
                        dirty_profiles.append(updated_prof)
                    all_events.extend(evs)
                    all_contacts.extend(cts)
                    serper_queries += q_cnt
                except Exception as exc:
                    errors.append(
                        {
                            "institution_id": inst["id"],
                            "name": inst.get("name", ""),
                            "error": str(exc)[:240],
                        }
                    )

        if dirty_profiles:
            self.store.upsert_profiles(dirty_profiles)
        ev_upserted = self.store.upsert_events(all_events)
        ct_upserted = self.store.upsert_contacts(all_contacts)
        return {
            "processed": len(insts),
            "upserted": ev_upserted,
            "profiles_updated": len(dirty_profiles),
            "contacts_upserted": ct_upserted,
            "serper_queries_used": serper_queries,
            "error_count": len(errors),
            "errors": errors[:20],
        }
