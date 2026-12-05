from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional
import requests

from services.mandy.store import MandyStore, API_DIR

DEFAULT_USER_AGENT = "byProforma-Mandy/1.0 (institutional-research@byproforma.com)"
CACHE_DIR = API_DIR / "data" / "mandy_cache"


class PoliteHttpClient:
    """Rate-limited HTTP client respecting public API limits (SEC 10 req/s, ProPublica, IRS)."""

    def __init__(self, min_interval_s: float = 0.15, user_agent: str = DEFAULT_USER_AGENT):
        self.min_interval_s = min_interval_s
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self._last_ts: Dict[str, float] = {}

    def get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: int = 30,
        stream: bool = False,
        headers: Optional[Dict[str, str]] = None,
        retries: int = 3,
    ) -> requests.Response:
        from urllib.parse import urlparse

        host = urlparse(url).netloc
        last_exc: Optional[Exception] = None
        for attempt in range(retries):
            elapsed = time.monotonic() - self._last_ts.get(host, 0.0)
            if elapsed < self.min_interval_s:
                time.sleep(self.min_interval_s - elapsed)
            self._last_ts[host] = time.monotonic()
            try:
                resp = self.session.get(url, params=params, timeout=timeout, stream=stream, headers=headers)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"HTTP GET failed for {url}: {last_exc}")


class BaseAgent(ABC):
    agent_name: str = "BaseAgent"
    stage: str = "generic"

    def __init__(self, store: MandyStore, http: Optional[PoliteHttpClient] = None):
        self.store = store
        self.http = http or PoliteHttpClient()
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        run_id = f"{self.stage}_{uuid.uuid4().hex[:12]}"
        self.store.log_run_start(run_id, self.agent_name, self.stage, kwargs)
        try:
            result = self.run(**kwargs)
            self.store.log_run_finish(
                run_id,
                status="completed",
                items_processed=int(result.get("processed", 0)),
                items_upserted=int(result.get("upserted", 0)),
            )
            result["run_id"] = run_id
            result["agent"] = self.agent_name
            return result
        except Exception as exc:
            self.store.log_run_finish(run_id, status="failed", error_message=str(exc))
            raise

    @abstractmethod
    def run(self, **kwargs: Any) -> Dict[str, Any]:
        raise NotImplementedError
