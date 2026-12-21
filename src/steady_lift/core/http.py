"""HTTP access to public sources.

Every request goes through HttpClient. It enforces the allowlist in
config/sources.yaml on every redirect hop (host and, where configured, path
prefix), per-source rate limits, a declared User-Agent for the SEC, retries with
backoff, a size limit, a disk cache in .cache/http and an offline mode that only
replays recorded responses from tests/fixtures/http. URLs that carry signatures
or API keys never reach logs, errors, caches or provenance records.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

import requests
import yaml

from .. import __version__
from . import repo_root
from .provenance import check_utc_timestamp, utc_now

__all__ = [
    "Download",
    "FetchError",
    "Fetched",
    "HttpClient",
    "NetworkPolicyError",
    "OfflineFixtureMissing",
    "Response",
    "SourceRequestError",
    "display_url",
    "request_key",
    "utc_now",
]

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
REDIRECT_STATUS = frozenset({301, 302, 303, 307, 308})
DEFAULTS = {
    "max_requests_per_second": 1.0,
    "cache_ttl_hours": 24.0,
    "timeout_seconds": 30.0,
    "max_bytes": 100 * 1024 * 1024,
    "max_wait_seconds": 120.0,
    # A slow but steady trickle never trips the read timeout; this caps the whole transfer.
    "max_transfer_seconds": 900.0,
}


class FetchError(RuntimeError):
    """A public source could not be read, or its answer was unusable."""


class NetworkPolicyError(FetchError):
    """A request broke the network policy: unlisted host or path, plain http, missing User-Agent."""


class OfflineFixtureMissing(FetchError, FileNotFoundError):
    """Offline mode has no recorded response for a request."""


class SourceRequestError(FetchError):
    """A public source still answered with an error after all retries."""


@dataclass(frozen=True)
class Response:
    """A response body held in memory, with the facts needed for a Source record."""

    content: bytes
    retrieved_at: str
    url: str = ""
    from_cache: bool = False

    def json(self) -> Any:
        """Decode the body as JSON."""
        try:
            return json.loads(self.content)
        except (UnicodeError, ValueError) as exc:
            raise FetchError("public source did not return valid JSON") from exc

    def text(self, encoding: str = "utf-8") -> str:
        """Decode the body as text."""
        return self.content.decode(encoding)


@dataclass(frozen=True)
class Download:
    """A response body streamed to a file in the cache."""

    path: Path
    retrieved_at: str
    url: str = ""
    from_cache: bool = False


@dataclass(frozen=True)
class Fetched:
    """Decoded data plus provenance facts (convenience wrapper)."""

    url: str
    data: Any
    retrieved_at: str
    from_cache: bool = False


def request_key(
    method: str, url: str, params: Mapping[str, Any] | None = None, body: Any = None
) -> str:
    """Return a stable SHA-256 key for a request; used for the cache and the fixtures."""
    payload = json.dumps(
        {"method": method.upper(), "url": url, "params": dict(params or {}), "body": body},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def display_url(url: str, params: Mapping[str, Any] | None) -> str:
    """Return the URL with its query string, for provenance records."""
    if not params:
        return url
    return f"{url}?{urlencode(sorted((k, str(v)) for k, v in params.items()))}"


def user_agent_problem(root: Path | str | None = None) -> str | None:
    """Say why a live run cannot declare its SEC User-Agent, or return None when it can."""
    base = Path(root) if root else repo_root()
    config = yaml.safe_load((base / "config" / "sources.yaml").read_text(encoding="utf-8"))
    name = config.get("user_agent_env", "SL_USER_AGENT")
    if "@" in os.environ.get(name, ""):
        return None
    return (
        f"Set {name} to your organization and a contact email before a live run; "
        "SEC EDGAR requires it"
    )


class HttpClient:
    """The only way Steady Lift code reaches the network."""

    def __init__(
        self,
        *,
        offline: bool = False,
        root: Path | str | None = None,
        use_cache: bool = True,
        record_fixtures: bool = False,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        max_retries: int = 4,
        redirect_limit: int = 3,
        cache_dir: Path | str | None = None,
    ) -> None:
        self.root = Path(root) if root else repo_root()
        config = yaml.safe_load((self.root / "config" / "sources.yaml").read_text(encoding="utf-8"))
        self.user_agent_env: str = config.get("user_agent_env", "SL_USER_AGENT")
        self._hosts: dict[str, tuple[str, dict[str, Any]]] = {}
        for name, spec in (config.get("sources") or {}).items():
            for host in spec["hosts"]:
                self._hosts[host.lower()] = (name, {**DEFAULTS, **spec})
        self.offline = offline
        self.use_cache = use_cache and not offline
        self.record_fixtures = record_fixtures and not offline
        self.cache_dir = Path(cache_dir) if cache_dir else self.root / ".cache" / "http"
        self.fixture_dir = self.root / "tests" / "fixtures" / "http"
        self.max_retries = max_retries
        self.redirect_limit = redirect_limit
        self._session = session
        self._sleep = sleep
        self._clock = clock
        self._last_call: dict[str, float] = {}

    def monotonic(self) -> float:
        """Read the clock used for throttling and waiting; tests replace it."""
        return self._clock()

    def pause(self, seconds: float) -> None:
        """Wait with the sleep function used for throttling; tests replace it."""
        self._sleep(seconds)

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._session is not None:
            self._session.close()

    @property
    def allowed_hosts(self) -> list[str]:
        """Host names listed in config/sources.yaml."""
        return sorted(self._hosts)

    # -- public interface ----------------------------------------------------------

    def fetch(
        self,
        url: str,
        body: Any = None,
        *,
        params: Mapping[str, Any] | None = None,
        cache: bool = True,
        ttl_seconds: float | None = None,
    ) -> Response:
        """GET (or POST when a JSON body is given) and return the body in memory."""
        method = "GET" if body is None else "POST"
        name, spec = self._source_for(url)
        key = request_key(method, url, params, body)
        shown = display_url(url, params)
        if self.offline:
            meta, path = self._fixture(key, method, shown)
            return Response(path.read_bytes(), meta["retrieved_at"], meta.get("url", shown))
        if cache and self.use_cache:
            hit = self._cached(key, spec, ttl_seconds)
            if hit is not None:
                meta, path = hit
                return Response(path.read_bytes(), meta["retrieved_at"], meta["url"], True)
        with tempfile.TemporaryFile() as sink:
            self._transfer(method, url, params, body, name, spec, sink, spec["max_bytes"])
            sink.seek(0)
            content = sink.read()
        stamp = utc_now()
        if cache and self.use_cache:
            self._store(self.cache_dir, key, method, shown, stamp, content)
        if self.record_fixtures:
            self._store(self.fixture_dir, key, method, shown, stamp, content)
        return Response(content, stamp, shown)

    def download(
        self,
        url: str,
        body: Any = None,
        *,
        params: Mapping[str, Any] | None = None,
        ttl_seconds: float | None = None,
        max_bytes: int | None = None,
    ) -> Download:
        """Stream a large response (archives, workbooks) into the cache and return its path."""
        method = "GET" if body is None else "POST"
        name, spec = self._source_for(url)
        key = request_key(method, url, params, body)
        shown = display_url(url, params)
        if self.offline:
            meta, path = self._fixture(key, method, shown)
            return Download(path, meta["retrieved_at"], meta.get("url", shown))
        hit = self._cached(key, spec, ttl_seconds) if self.use_cache else None
        if hit is not None:
            meta, path = hit
            return Download(path, meta["retrieved_at"], meta["url"], True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target = self.cache_dir / f"{key}.body"
        with tempfile.NamedTemporaryFile(dir=self.cache_dir, delete=False) as sink:
            temporary = Path(sink.name)
            try:
                self._transfer(
                    method, url, params, body, name, spec, sink, max_bytes or spec["max_bytes"]
                )
                sink.flush()
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        stamp = utc_now()
        self._write_meta(self.cache_dir, key, method, shown, stamp)
        if self.record_fixtures:
            self._store(self.fixture_dir, key, method, shown, stamp, target.read_bytes())
        return Download(target, stamp, shown)

    def cached(
        self,
        url: str,
        body: Any = None,
        *,
        params: Mapping[str, Any] | None = None,
        ttl_seconds: float | None = None,
    ) -> Download | None:
        """Return a fresh cached response without touching the network, or None."""
        if not self.use_cache:
            return None
        method = "GET" if body is None else "POST"
        _, spec = self._source_for(url)
        hit = self._cached(request_key(method, url, params, body), spec, ttl_seconds)
        if hit is None:
            return None
        meta, path = hit
        return Download(path, meta["retrieved_at"], meta["url"], True)

    def invalidate(
        self, url: str, body: Any = None, *, params: Mapping[str, Any] | None = None
    ) -> None:
        """Forget one cached response, for example after a provider error."""
        method = "GET" if body is None else "POST"
        key = request_key(method, url, params, body)
        for suffix in (".body", ".meta.json"):
            (self.cache_dir / f"{key}{suffix}").unlink(missing_ok=True)

    def get_json(self, url: str, params: Mapping[str, Any] | None = None) -> Fetched:
        """GET a JSON document."""
        r = self.fetch(url, params=params)
        return Fetched(r.url, r.json(), r.retrieved_at, r.from_cache)

    def post_json(self, url: str, body: Any) -> Fetched:
        """POST a JSON body and return the JSON answer."""
        r = self.fetch(url, body)
        return Fetched(r.url, r.json(), r.retrieved_at, r.from_cache)

    def get_text(self, url: str, params: Mapping[str, Any] | None = None) -> Fetched:
        """GET a text document, for example a CSV list."""
        r = self.fetch(url, params=params)
        return Fetched(r.url, r.text(), r.retrieved_at, r.from_cache)

    # -- policy ------------------------------------------------------------------------

    def _source_for(self, url: str) -> tuple[str, dict[str, Any]]:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if (
            parts.scheme != "https"
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
        ):
            raise NetworkPolicyError(f"only plain https URLs are allowed (host {host!r})")
        if host not in self._hosts:
            raise NetworkPolicyError(f"host {host!r} is not listed in config/sources.yaml")
        name, spec = self._hosts[host]
        prefixes = spec.get("paths")
        if prefixes and not any(parts.path.startswith(p) for p in prefixes):
            raise NetworkPolicyError(f"path on {host!r} is not listed in config/sources.yaml")
        return name, spec

    def _headers(self, name: str, spec: dict[str, Any]) -> dict[str, str]:
        if spec.get("requires_user_agent"):
            agent = os.environ.get(self.user_agent_env, "").strip()
            if "@" not in agent:
                raise NetworkPolicyError(
                    f"{name} requires a declared User-Agent: set {self.user_agent_env} to an "
                    "organization name and contact email, for example "
                    "'Example Org research contact@example.com'"
                )
        else:
            agent = f"steady-lift/{__version__}"
        return {"User-Agent": agent, "Accept-Encoding": "gzip, deflate"}

    def _throttle(self, name: str, spec: dict[str, Any]) -> None:
        interval = 1.0 / float(spec["max_requests_per_second"])
        last = self._last_call.get(name)
        if last is not None:
            wait = interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_call[name] = self._clock()

    @staticmethod
    def _retry_delay(response: requests.Response | None, attempt: int) -> float:
        header = response.headers.get("Retry-After", "").strip() if response is not None else ""
        if header:
            if header.isdigit():
                return float(header)
            try:
                return max(0.0, (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError):
                pass
        return float(2**attempt)

    # -- transport ---------------------------------------------------------------------

    def _transfer(
        self,
        method: str,
        url: str,
        params: Mapping[str, Any] | None,
        body: Any,
        name: str,
        spec: dict[str, Any],
        sink: Any,
        max_bytes: int,
    ) -> None:
        send_params = dict(params or {})
        key_env, key_param = spec.get("api_key_env"), spec.get("api_key_param")
        if key_env and key_param and os.environ.get(key_env):
            send_params[key_param] = os.environ[key_env]  # never cached, logged or recorded
        if self._session is None:
            self._session = requests.Session()
        problem = "no answer"
        for attempt in range(self.max_retries + 1):
            response = None
            try:
                response = self._follow(method, url, send_params, body, name, spec)
                status = response.status_code
                if 200 <= status < 300:
                    size = 0
                    limit = self._clock() + float(spec["max_transfer_seconds"])
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        size += len(chunk)
                        if size > max_bytes:
                            raise SourceRequestError(f"{name}: response exceeds {max_bytes} bytes")
                        if self._clock() > limit:
                            raise SourceRequestError(
                                f"{name}: transfer took longer than "
                                f"{spec['max_transfer_seconds']:.0f} seconds"
                            )
                        sink.write(chunk)
                    return
                problem = f"HTTP {status}"
                if status not in RETRY_STATUS:
                    raise SourceRequestError(
                        f"{name}: {problem} for {method} {urlsplit(url).hostname}"
                    )
            except requests.RequestException as exc:
                problem = type(exc).__name__
            finally:
                if response is not None:
                    response.close()
            if attempt == self.max_retries:
                break
            delay = self._retry_delay(response, attempt)
            if delay > float(spec["max_wait_seconds"]):
                break
            sink.seek(0)
            sink.truncate()
            self._sleep(delay)
        raise SourceRequestError(
            f"{name}: {problem} for {method} {urlsplit(url).hostname} after {attempt + 1} attempts"
        )

    def _follow(
        self,
        method: str,
        url: str,
        params: dict[str, Any],
        body: Any,
        name: str,
        spec: dict[str, Any],
    ) -> requests.Response:
        """Send one request and follow redirects, checking every hop against the allowlist."""
        current, current_name, current_spec = url, name, spec
        for hop in range(self.redirect_limit + 1):
            self._throttle(current_name, current_spec)
            response = self._session.request(  # type: ignore[union-attr]
                method,
                current,
                params=(params or None) if hop == 0 else None,
                json=body,
                headers=self._headers(current_name, current_spec),
                timeout=float(current_spec["timeout_seconds"]),
                allow_redirects=False,
                stream=True,
            )
            if response.status_code not in REDIRECT_STATUS:
                return response
            location = response.headers.get("Location", "")
            response.close()
            if method != "GET" or not location:
                raise SourceRequestError(
                    f"{name}: unexpected redirect from {urlsplit(url).hostname}"
                )
            current = urljoin(current, location)
            current_name, current_spec = self._source_for(current)
        raise SourceRequestError(f"{name}: too many redirects from {urlsplit(url).hostname}")

    # -- cache and fixtures --------------------------------------------------------------

    def _cached(
        self, key: str, spec: dict[str, Any], ttl_seconds: float | None
    ) -> tuple[dict[str, Any], Path] | None:
        meta_path, body_path = self.cache_dir / f"{key}.meta.json", self.cache_dir / f"{key}.body"
        if not (meta_path.is_file() and body_path.is_file()):
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            age = datetime.now(UTC) - datetime.fromisoformat(meta["retrieved_at"])
        except (OSError, ValueError, KeyError):
            return None
        ttl = ttl_seconds if ttl_seconds is not None else float(spec["cache_ttl_hours"]) * 3600
        if ttl <= 0 or age > timedelta(seconds=ttl):
            return None
        return meta, body_path

    def _fixture(self, key: str, method: str, shown: str) -> tuple[dict[str, Any], Path]:
        meta_path, body_path = (
            self.fixture_dir / f"{key}.meta.json",
            self.fixture_dir / f"{key}.body",
        )
        if not (meta_path.is_file() and body_path.is_file()):
            raise OfflineFixtureMissing(
                f"no offline fixture for {method} {shown}; expected "
                f"tests/fixtures/http/{key}.meta.json and .body (see tests/fixtures/README.md)"
            )
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        check_utc_timestamp(meta["retrieved_at"])
        return meta, body_path

    @staticmethod
    def _write_meta(folder: Path, key: str, method: str, shown: str, stamp: str) -> None:
        meta = {"method": method, "url": shown, "retrieved_at": stamp}
        text = json.dumps(meta, sort_keys=True, indent=2) + "\n"
        (folder / f"{key}.meta.json").write_text(text, encoding="utf-8")

    def _store(
        self, folder: Path, key: str, method: str, shown: str, stamp: str, content: bytes
    ) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{key}.body").write_bytes(content)
        self._write_meta(folder, key, method, shown, stamp)
