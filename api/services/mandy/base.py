from __future__ import annotations

import logging
import threading
import time
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests

from services.mandy.store import API_DIR, MandyStore

logger = logging.getLogger("mandy")

DEFAULT_USER_AGENT = "byProforma-Mandy/1.0 (institutional-research@byproforma.com)"
CACHE_DIR = API_DIR / "data" / "mandy_cache"


class PoliteHttpClient:
    """
    Thread-safe, rate-limited HTTP client respecting public API limits
    (SEC 10 req/s, ProPublica, IRS) with per-thread sessions and atomic cache downloads.
    """

    def __init__(self, min_interval_s: float = 0.15, user_agent: str = DEFAULT_USER_AGENT):
        self.min_interval_s = min_interval_s
        self.user_agent = user_agent
        self._local = threading.local()
        self._host_locks_guard = threading.Lock()
        self._host_locks: Dict[str, threading.Lock] = {}
        self._last_ts: Dict[str, float] = {}
        self._file_locks_guard = threading.Lock()
        self._file_locks: Dict[Path, threading.Lock] = {}

    @property
    def session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": self.user_agent})
            self._local.session = sess
        return sess

    def _host_lock(self, host: str) -> threading.Lock:
        with self._host_locks_guard:
            lock = self._host_locks.get(host)
            if lock is None:
                lock = threading.Lock()
                self._host_locks[host] = lock
            return lock

    def _file_lock(self, path: Path) -> threading.Lock:
        with self._file_locks_guard:
            lock = self._file_locks.get(path)
            if lock is None:
                lock = threading.Lock()
                self._file_locks[path] = lock
            return lock

    def _wait_slot(self, host: str) -> None:
        lock = self._host_lock(host)
        with lock:
            elapsed = time.monotonic() - self._last_ts.get(host, 0.0)
            if elapsed < self.min_interval_s:
                time.sleep(self.min_interval_s - elapsed)
            self._last_ts[host] = time.monotonic()

    def get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: int = 30,
        stream: bool = False,
        headers: Optional[Dict[str, str]] = None,
        retries: int = 3,
    ) -> requests.Response:
        host = urlparse(url).netloc
        last_exc: Optional[Exception] = None
        for attempt in range(retries):
            self._wait_slot(host)
            try:
                resp = self.session.get(
                    url, params=params, timeout=timeout, stream=stream, headers=headers
                )
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    retry_after = resp.headers.get("Retry-After")
                    delay = float(retry_after) if (retry_after and retry_after.isdigit()) else 1.5 * (attempt + 1)
                    time.sleep(min(delay, 10.0))
                    continue
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"HTTP GET failed for {url}: {last_exc}")

    def post(
        self,
        url: str,
        json: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 20,
        retries: int = 2,
    ) -> requests.Response:
        host = urlparse(url).netloc
        last_exc: Optional[Exception] = None
        for attempt in range(retries):
            self._wait_slot(host)
            try:
                resp = self.session.post(url, json=json, headers=headers, timeout=timeout)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"HTTP POST failed for {url}: {last_exc}")

    def download_to_cache(
        self,
        url: str,
        cache_path: Path,
        *,
        force_refresh: bool = False,
        timeout: int = 180,
        chunk_size: int = 1024 * 512,
    ) -> Optional[Path]:
        """Thread-safe atomic file download to local cache."""
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if cache_path.exists() and not force_refresh:
            return cache_path
        lock = self._file_lock(cache_path)
        with lock:
            if cache_path.exists() and not force_refresh:
                return cache_path
            resp = self.get(url, stream=True, timeout=timeout)
            if resp.status_code != 200:
                return None
            tmp = cache_path.with_name(f"{cache_path.name}.{threading.get_ident()}.tmp")
            try:
                with tmp.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=chunk_size):
                        if chunk:
                            f.write(chunk)
                tmp.replace(cache_path)
            finally:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
            return cache_path


class BaseAgent(ABC):
    agent_name: str = "BaseAgent"
    stage: str = "generic"

    def __init__(self, store: MandyStore, http: Optional[PoliteHttpClient] = None):
        self.store = store
        self.http = http or PoliteHttpClient()
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        run_id = f"{self.stage}_{uuid.uuid4().hex[:12]}"
        t0 = time.monotonic()
        self.store.log_run_start(run_id, self.agent_name, self.stage, kwargs)
        try:
            result = self.run(**kwargs)
            errors = result.get("errors") or []
            err_msg = None
            if isinstance(errors, list) and errors:
                err_msg = f"{len(errors)} item warning(s): {errors[0].get('error', '')}"[:400]
            self.store.log_run_finish(
                run_id,
                status="completed",
                items_processed=int(result.get("processed", 0)),
                items_upserted=int(result.get("upserted", 0)),
                error_message=err_msg,
            )
            result["run_id"] = run_id
            result["agent"] = self.agent_name
            result["duration_s"] = round(time.monotonic() - t0, 2)
            return result
        except Exception as exc:
            logger.exception("Agent %s failed", self.agent_name)
            self.store.log_run_finish(run_id, status="failed", error_message=str(exc)[:500])
            raise

    @abstractmethod
    def run(self, **kwargs: Any) -> Dict[str, Any]:
        raise NotImplementedError
