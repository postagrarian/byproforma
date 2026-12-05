from __future__ import annotations

import html
import io
import os
import re
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from dotenv import load_dotenv

from services.mandy.base import BaseAgent
from services.mandy.filing_extractor import extract_allocation_from_prose
from services.mandy.models import (
    ContactRecord,
    MandateEventRecord,
    PRIMARY_CONSULTANTS,
    SINGLE_SLEEVE_MANAGERS,
    classify_contact_role,
    match_known_firms,
)
from services.mandy.store import API_DIR

# Ensure api/.env is loaded when invoked via CLI scripts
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
            if txt:
                self.links.append((txt, self._cur_href))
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
    text = f"{headline} {snippet}".strip()
    low = text.lower()
    entities = match_known_firms(text)
    size_usd = extract_mandate_size_usd(text)

    if re.search(r"\b(rfp|request for proposal|issues? (?:an? )?rfp|seeks? (?:an? )?(?:ocio|investment consultant|general consultant|manager)|launches? (?:an? )?(?:ocio|consultant|manager) search|in search of (?:an? )?ocio)\b", low):
        return "rfp", 0.92, entities, size_usd

    if re.search(r"\b(ocio firm|investment firm|asset manager|consulting firm)\b", low) and re.search(r"\b(president|ceo|chief executive|partner|board of directors)\b", low):
        return "news", 0.60, entities, size_usd

    if re.search(r"\b(replaces?|terminates?|drops?|parts? ways|ousts?|fires?|switches? from)\b", low) and (
        entities or any(k in low for k in ("ocio", "consultant", "manager", "advisor", "adviser"))
    ) and not re.search(r"\b(job blast|making moves)\b", low):
        return "termination", 0.88, entities, size_usd

    is_it_cio = bool(re.search(r"\b(chief information officer|healthcare it|orbie|cybersecurity|software|cloud|digital transformation|cio\.com|it news)\b", low))
    is_inv_cio = bool(re.search(r"\b(chief investment officer|head of investments|director of investments)\b", low)) or (
        bool(re.search(r"\bcio\b", low))
        and not is_it_cio
        and bool(re.search(r"\b(pension|endowment|foundation|retirement|investment|fund|ocio|asset|portfolio|trust|institutional)\b", low))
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

    if re.search(r"\b(ocio|outsourced cio)\b", low) and re.search(r"\b(review|considers?|mulls?|explores?|weighs?|evaluat|rfp|search)\b", low):
        return "mandate_review", 0.80, entities, size_usd

    return "news", 0.55, entities, size_usd


def split_gnews_title(raw_title: str) -> Tuple[str, str]:
    if " - " in raw_title:
        parts = raw_title.rsplit(" - ", 1)
        return parts[0].strip(), parts[1].strip()
    return raw_title.strip(), "Google News"


def is_industry_survey_document(title: str, text: str, matched_firms: List[str]) -> bool:
    """
    Detect industry OCIO directories / buyer's guides / ranking surveys that mention 4+
    competing OCIO/consultant platforms so they are not misattributed to one institution.
    """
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

    Extracts OCIO/consultant relationships, incumbent managers, asset allocations,
    RFPs, and mandate changes from:
      1) Serper.dev Google Search (when SERPER_API_KEY is configured):
         - Service provider discovery (OCIO, consultant, asset manager disclosures)
         - `filetype:pdf` discovery & `pypdf` parsing of IPS, ACFR, Audited Financial Statements,
           and Board Minutes PDFs!
      2) Paywalled & public trade press headlines via Google News RSS
         (Pensions & Investments, Chief Investment Officer, FIN News, Institutional Investor, FundFire).
      3) Public institutional website scraping.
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

    # ── Serper.dev Google & PDF Discovery ────────────────────────────────────

    def _serper_search(self, query: str, num: int = 6) -> List[Dict[str, Any]]:
        if not self.serper_api_key:
            return []
        try:
            resp = self.http.session.post(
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
        """
        Download a discovered institutional PDF (IPS, ACFR, Audited Financials, Board Minutes),
        scan relevant pages via pypdf, and extract asset allocation + OCIO/consultant/managers.
        """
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
        keywords = ("asset allocation", "target allocation", "investment consultant", "ocio", "outsourced cio", "investment manager", "investment policy", "external manager")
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
            pat_ocio = re.compile(r"(?:ocio|outsourced\s+cio|discretionary).{0,120}" + re.escape(firm) + r"|" + re.escape(firm) + r".{0,120}(?:ocio|outsourced\s+cio|discretionary)", re.I)
            pat_cons = re.compile(r"(?:investment\s+consultant|general\s+consultant|investment\s+advis).{0,120}" + re.escape(firm) + r"|" + re.escape(firm) + r".{0,120}(?:investment\s+consultant|general\s+consultant)", re.I)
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

    def _serper_enrich_institution(
        self,
        inst: Dict[str, Any],
        search_name: str,
        parse_pdfs: bool = True,
    ) -> Tuple[List[Dict[str, Any]], int]:
        if not self.serper_api_key:
            return [], 0

        seg = inst.get("segment")
        if seg == "insurance":
            q_sp = f'"{search_name}" ("investment manager" OR "asset manager" OR "OCIO" OR "Conning" OR "NEAM" OR "Wellington" OR "BlackRock" OR "Goldman Sachs" OR "PIMCO" OR "J.P. Morgan" OR "SLC Management")'
        else:
            q_sp = f'"{search_name}" ("OCIO" OR "outsourced CIO" OR "investment consultant" OR "Cambridge Associates" OR "Mercer" OR "NEPC" OR "Callan" OR "Meketa" OR "Russell Investments" OR "Aon" OR "WTW" OR "Agility" OR "Commonfund" OR "SEI" OR "J.P. Morgan" OR "RVK")'

        q_pdf = f'"{search_name}" filetype:pdf ("asset allocation" OR "investment policy" OR "investment consultant" OR "OCIO" OR "ACFR" OR "audited financial")'

        queries_used = 0
        sp_results = self._serper_search(q_sp, num=6)
        queries_used += 1
        pdf_results = self._serper_search(q_pdf, num=4)
        queries_used += 1

        prof = self.store.get_profile(inst["id"]) or {"institution_id": inst["id"]}
        cits = list(prof.get("citations") or [])
        managers = list(prof.get("incumbent_managers") or [])
        events: List[Dict[str, Any]] = []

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
                elif (is_cons_ctx or firm in PRIMARY_CONSULTANTS) and not prof.get("investment_consultant"):
                    prof["investment_consultant"] = firm
                    prof["consultant_source"] = f"Web Search ({title[:60]})"
                    cits.append({"field": "investment_consultant", "value": firm, "source": title[:80], "url": link, "confidence": 0.80})
                if not any(m.get("name") == firm for m in managers):
                    role = "consultant" if firm in PRIMARY_CONSULTANTS else ("ocio" if is_ocio_ctx and firm not in SINGLE_SLEEVE_MANAGERS else "manager")
                    managers.append({
                        "name": firm,
                        "raw_name": firm,
                        "role": role,
                        "service_desc": snippet[:140],
                        "fee_usd": None,
                        "source": "Serper Web Discovery",
                    })

            if not prof.get("asset_allocation"):
                snip_alloc = extract_allocation_from_prose(snippet)
                if snip_alloc:
                    prof["asset_allocation"] = snip_alloc
                    prof["allocation_as_of"] = "Web"
                    cits.append({"field": "asset_allocation", "value": str(snip_alloc), "source": title[:80], "url": link, "confidence": 0.78})

        pdfs_parsed = 0
        for item in pdf_results:
            title = (item.get("title") or "").strip()
            snippet = (item.get("snippet") or "").strip()
            link = (item.get("link") or "").strip()
            if not link or not _relevant(f"{title} {snippet} {link}"):
                continue

            cits.append({
                "field": "discovered_pdf",
                "value": title[:100],
                "source": "Serper PDF Discovery",
                "url": link,
                "confidence": 0.85,
            })

            if parse_pdfs and pdfs_parsed < 2 and (link.lower().endswith(".pdf") or ".pdf" in link.lower()):
                if is_industry_survey_document(title, snippet, match_known_firms(f"{title} {snippet}")):
                    continue
                pdf_info = self._extract_pdf_intel(link)
                if pdf_info:
                    pdfs_parsed += 1
                    if pdf_info.get("asset_allocation") and (
                        not prof.get("asset_allocation")
                        or prof["asset_allocation"].get("pooled_funds_master_trust", 0) >= 60.0
                        or "public_securities_990" in prof["asset_allocation"]
                    ):
                        prof["asset_allocation"] = pdf_info["asset_allocation"]
                        prof["allocation_as_of"] = "PDF"
                        cits.append({
                            "field": "asset_allocation_pdf",
                            "value": str(pdf_info["asset_allocation"]),
                            "source": f"PDF pp.{pdf_info['pages_matched'][:3]} ({title[:60]})",
                            "url": link,
                            "confidence": 0.88,
                        })
                    if pdf_info.get("ocio") and not prof.get("current_ocio"):
                        prof["current_ocio"] = pdf_info["ocio"]
                        prof["ocio_source"] = f"PDF ({title[:60]})"
                    if pdf_info.get("consultant") and not prof.get("investment_consultant"):
                        prof["investment_consultant"] = pdf_info["consultant"]
                        prof["consultant_source"] = f"PDF ({title[:60]})"
                    for firm in pdf_info.get("firms") or []:
                        if not any(m.get("name") == firm for m in managers):
                            role = "consultant" if firm in PRIMARY_CONSULTANTS else "manager"
                            managers.append({
                                "name": firm,
                                "raw_name": firm,
                                "role": role,
                                "service_desc": f"Extracted from PDF: {title[:90]}",
                                "fee_usd": None,
                                "source": "Institutional PDF",
                            })

        prof["incumbent_managers"] = managers
        prof["citations"] = cits
        self.store.upsert_profile(prof)
        return events, queries_used

    # ── Google News RSS (Free Trade-Press Headlines) ─────────────────────────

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
                items.append({
                    "headline": headline,
                    "publication": pub,
                    "url": link,
                    "published_date": pub_date,
                    "snippet": snippet,
                })
        return items

    def _scrape_institution_website(
        self,
        inst: Dict[str, Any],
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

        base = website.rstrip("/")
        candidate_subpages: List[str] = []
        for link_txt, href in parser.links:
            lt = link_txt.lower()
            if any(k in lt for k in ("investment", "endowment", "treasury", "finance committee", "leadership", "annual report")):
                if href.startswith("/"):
                    href = base + href
                if href.startswith("http"):
                    if href.lower().endswith(".pdf") and any(k in lt for k in ("investment", "annual report", "endowment", "ips")):
                        ips_url = ips_url or href
                    elif len(candidate_subpages) < 2 and href not in candidate_subpages:
                        candidate_subpages.append(href)

        for sub_url in candidate_subpages:
            try:
                r2 = self.http.get(sub_url, timeout=12)
                if r2.status_code != 200 or "text/html" not in (r2.headers.get("content-type") or "").lower():
                    continue
                p2 = _VisibleTextParser()
                p2.feed(r2.text[:250_000])
                sub_text = " ".join(p2.chunks)
                firms_found.extend(match_known_firms(sub_text))
                for m in re.finditer(
                    r"\b([A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z\-']+)\s*[,–\-|]\s*(Chief Investment Officer|VP of Investments|Vice President of Investments|Managing Director of Investments|Treasurer|Chief Financial Officer)\b",
                    sub_text,
                ):
                    name, title = m.group(1).strip(), m.group(2).strip()
                    contacts.append(
                        ContactRecord(
                            institution_id=inst["id"],
                            full_name=name,
                            title=title,
                            role_category=classify_contact_role(title),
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

        for q in self.MARKET_SWEEP_QUERIES:
            items = self._fetch_gnews_rss(q, max_items=max_per_query)
            for it in items:
                processed += 1
                hl = it["headline"]
                hl_key = hl.lower()
                if hl_key in seen_headlines:
                    continue
                seen_headlines.add(hl_key)

                ev_type, conf, entities, size_usd = classify_headline(hl, it["snippet"])
                if ev_type == "news" and not entities:
                    continue

                inst_match = self.store.find_institution_by_name_match(hl)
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
    ) -> Dict[str, Any]:
        if mode == "market_sweep":
            return self.run_market_sweep()

        if institution_ids:
            insts = [x for iid in institution_ids if (x := self.store.get_institution(iid))]
        else:
            insts, _ = self.store.list_institutions(segment=segment, sort_by="aum_desc", limit=limit)

        all_events: List[Dict[str, Any]] = []
        all_contacts: List[Dict[str, Any]] = []
        processed = 0
        serper_queries = 0

        for inst in insts:
            processed += 1
            name = inst["name"]
            search_name = re.sub(r"\b(Defined Benefit Pension Plan|Retirement System|Employees'? Retirement System)\b", "", name, flags=re.I).strip()
            if len(search_name) < 5:
                search_name = name

            if use_serper and self.serper_api_key:
                s_events, q_cnt = self._serper_enrich_institution(inst, search_name, parse_pdfs=parse_pdfs)
                all_events.extend(s_events)
                serper_queries += q_cnt

            seg = inst.get("segment")
            if seg == "insurance":
                terms = '("OCIO" OR "asset manager" OR "investment" OR "chief investment officer" OR "Conning" OR "NEAM" OR "Wellington" OR "BlackRock" OR "Goldman")'
            else:
                terms = '("OCIO" OR "investment consultant" OR "RFP" OR "chief investment officer" OR "CIO" OR "endowment" OR "pension" OR "mandate")'

            query = f'"{search_name}" {terms}'
            items = self._fetch_gnews_rss(query, max_items=max_news_per_inst)
            for it in items:
                hl = it["headline"]
                core_tokens = [w for w in re.findall(r"[a-zA-Z]{4,}", search_name.lower()) if w not in {"foundation", "university", "college", "hospital", "health", "system", "pension", "retirement", "insurance", "company", "mutual", "trust", "fund", "plan", "state", "city", "county"}]
                comb_low = f"{hl} {it['snippet']}".lower()
                if core_tokens and not any(tok in comb_low for tok in core_tokens[:3]):
                    continue

                ev_type, conf, entities, size_usd = classify_headline(hl, it["snippet"])
                if ev_type == "news" and not entities and not any(k in comb_low for k in ("ocio", "consultant", "rfp", "cio", "chief investment", "investment committee")):
                    continue

                ev = MandateEventRecord(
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
                )
                all_events.append(ev.to_row())

            if scrape_websites and inst.get("website"):
                web_contacts, web_firms, ips_url = self._scrape_institution_website(inst)
                all_contacts.extend([c.to_row() for c in web_contacts])
                if web_firms or ips_url:
                    prof = self.store.get_profile(inst["id"]) or {"institution_id": inst["id"]}
                    cits = list(prof.get("citations") or [])
                    if ips_url:
                        cits.append({
                            "field": "ips_or_annual_report",
                            "value": ips_url,
                            "source": "Institution Website",
                            "url": ips_url,
                            "confidence": 0.85,
                        })
                    if web_firms:
                        cits.append({
                            "field": "website_firm_mentions",
                            "value": ", ".join(web_firms),
                            "source": "Institution Website",
                            "url": inst["website"],
                            "confidence": 0.70,
                        })
                    prof["citations"] = cits
                    self.store.upsert_profile(prof)

        ev_upserted = self.store.upsert_events(all_events)
        ct_upserted = self.store.upsert_contacts(all_contacts)
        return {
            "processed": processed,
            "upserted": ev_upserted,
            "contacts_upserted": ct_upserted,
            "serper_queries_used": serper_queries,
        }
