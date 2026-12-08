"""IP reputation checks: ip-api.com proxy flag and Scamalytics fraud score.

Standard library only. Parsing is kept in pure functions (parse_ip_api,
parse_scamalytics, normalize_proxy) so it can be checked without network access.

API facts used here, and where they came from:
- ip-api.com free JSON endpoint is http://ip-api.com/json/{query}, HTTP only,
  45 requests/minute per caller IP, headers X-Rl (remaining) and X-Ttl (seconds
  to reset), HTTP 429 over the limit. Source: https://ip-api.com/docs/api:json
- Scamalytics v3 endpoint is https://api11.scamalytics.com/v3/{username}?key=..&ip=..
  (api12 for EU), optional test=1, HTTP 401 for a bad key, response wrapped in a
  "scamalytics" object. Source: https://docs.scamalytics.com/ip-fraud-risk-api/v3/
- NOT confirmed against a live response: the name of the error-text field on a
  Scamalytics status "error" reply, and whether "credits" sits inside the
  "scamalytics" object or beside it. Both are read leniently below.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

IP_API_FIELDS = "status,message,query,country,countryCode,isp,org,as,mobile,proxy,hosting"
SCAMALYTICS_HOSTS = {"us": "api11.scamalytics.com", "eu": "api12.scamalytics.com"}
MAX_BODY_BYTES = 1 << 20


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict
    body: bytes


Fetch = Callable[[str, Optional[str], float], HttpResponse]


def http_get(url: str, proxy_url: Optional[str], timeout: float) -> HttpResponse:
    # An explicit (possibly empty) mapping stops urllib from picking up
    # HTTP_PROXY/HTTPS_PROXY from the environment.
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    try:
        with opener.open(url, timeout=timeout) as response:
            headers = {k.lower(): v for k, v in response.headers.items()}
            return HttpResponse(response.status, headers, response.read(MAX_BODY_BYTES))
    except urllib.error.HTTPError as error:
        headers = {k.lower(): v for k, v in error.headers.items()}
        return HttpResponse(error.code, headers, error.read(MAX_BODY_BYTES))


@dataclass(frozen=True)
class Config:
    scamalytics_username: Optional[str] = None
    scamalytics_key: Optional[str] = None
    scamalytics_region: str = "us"
    scamalytics_test_mode: bool = False
    scamalytics_max_score: Optional[int] = None  # None = report the score, do not gate on it
    timeout_seconds: float = 10.0
    cache_ttl_seconds: float = 600.0

    @classmethod
    def from_env(cls, env=os.environ) -> "Config":
        region = env.get("SCAMALYTICS_REGION", "us").strip().lower()
        if region not in SCAMALYTICS_HOSTS:
            raise ValueError(f"SCAMALYTICS_REGION must be one of {sorted(SCAMALYTICS_HOSTS)}")
        max_score_text = env.get("SCAMALYTICS_MAX_SCORE", "").strip()
        max_score = int(max_score_text) if max_score_text else None
        if max_score is not None and not 0 <= max_score <= 100:
            raise ValueError("SCAMALYTICS_MAX_SCORE must be between 0 and 100")
        return cls(
            scamalytics_username=env.get("SCAMALYTICS_USERNAME", "").strip() or None,
            scamalytics_key=env.get("SCAMALYTICS_KEY", "").strip() or None,
            scamalytics_region=region,
            scamalytics_test_mode=env.get("SCAMALYTICS_TEST_MODE", "0").strip() == "1",
            scamalytics_max_score=max_score,
            timeout_seconds=float(env.get("PROXYCHECK_TIMEOUT_SECONDS", "10")),
            cache_ttl_seconds=float(env.get("PROXYCHECK_CACHE_TTL_SECONDS", "600")),
        )


def load_env_file(path: str) -> None:
    """Load KEY=VALUE lines into os.environ without overriding existing variables."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def validate_public_ip(text: str) -> str:
    address = ipaddress.ip_address(text.strip())
    if not address.is_global:
        raise ValueError("not a public IP address")
    return str(address)


def normalize_proxy(text: str) -> str:
    """Accept http://user:pass@host:port, host:port or host:port:user:pass.

    Only HTTP proxies are supported: urllib has no SOCKS support.
    """
    text = text.strip()
    if "://" not in text:
        parts = text.split(":")
        if len(parts) == 2:
            text = f"http://{parts[0]}:{parts[1]}"
        elif len(parts) == 4:
            user = urllib.parse.quote(parts[2], safe="")
            password = urllib.parse.quote(parts[3], safe="")
            text = f"http://{user}:{password}@{parts[0]}:{parts[1]}"
        else:
            raise ValueError("proxy must be host:port, host:port:user:pass or an http:// URL")
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme != "http":
        raise ValueError("only http:// proxies are supported")
    if not parsed.hostname or parsed.port is None:
        raise ValueError("proxy needs a host and a port")
    return text


def _int_header(headers: dict, name: str) -> Optional[int]:
    try:
        return int(headers.get(name, ""))
    except ValueError:
        return None


def _decode_json_object(body: bytes) -> Optional[dict]:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def parse_ip_api(response: HttpResponse) -> dict:
    result = {"source": "ip-api.com", "ok": False, "passed": None}
    if response.status == 429:
        result["error"] = "rate_limited"
        result["retry_after_seconds"] = _int_header(response.headers, "x-ttl")
        return result
    if response.status != 200:
        result["error"] = f"http_{response.status}"
        return result
    data = _decode_json_object(response.body)
    if data is None:
        result["error"] = "invalid_json"
        return result
    if data.get("status") != "success":
        result["error"] = str(data.get("message") or "status_not_success")
        return result
    if not isinstance(data.get("proxy"), bool) or not isinstance(data.get("query"), str):
        result["error"] = "unexpected_response_shape"
        return result
    result.update(
        ok=True,
        ip=data["query"],
        proxy=data["proxy"],
        hosting=data.get("hosting"),
        mobile=data.get("mobile"),
        country=data.get("country"),
        country_code=data.get("countryCode"),
        isp=data.get("isp"),
        org=data.get("org"),
        asn=data.get("as"),
        passed=data["proxy"] is False,
    )
    return result


def parse_scamalytics(response: HttpResponse, max_score: Optional[int]) -> dict:
    result = {"source": "scamalytics.com", "ok": False, "passed": None}
    if response.status == 401:
        result["error"] = "invalid_credentials"
        return result
    data = _decode_json_object(response.body)
    if data is None:
        result["error"] = f"http_{response.status}" if response.status != 200 else "invalid_json"
        return result
    block = data.get("scamalytics")
    if not isinstance(block, dict):
        result["error"] = "unexpected_response_shape"
        return result
    if block.get("status") != "ok":
        result["error"] = str(block.get("error") or block.get("message") or "status_error")
        return result
    score = block.get("scamalytics_score")
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
        result["error"] = "unexpected_response_shape"
        return result
    credits = block.get("credits") if isinstance(block.get("credits"), dict) else data.get("credits")
    result.update(
        ok=True,
        ip=block.get("ip"),
        mode=block.get("mode"),
        fraud_score=score,
        risk=block.get("scamalytics_risk"),
        report_url=block.get("scamalytics_url"),
        credits_remaining=credits.get("remaining") if isinstance(credits, dict) else None,
        max_score=max_score,
        passed=None if max_score is None else score <= max_score,
    )
    return result


def overall_verdict(ip_api: dict, scamalytics: dict) -> Optional[bool]:
    """False if either check failed, True if both succeeded and none failed, else None."""
    if ip_api.get("passed") is False or scamalytics.get("passed") is False:
        return False
    if ip_api.get("passed") is True and scamalytics.get("ok"):
        return True
    return None


class ProxyChecker:
    def __init__(self, config: Config, fetch: Fetch = http_get,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._config = config
        self._fetch = fetch
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._ip_api_blocked_until = 0.0
        self._cache: dict = {}

    def _cache_get(self, key: tuple) -> Optional[dict]:
        with self._lock:
            entry = self._cache.get(key)
            if entry and entry[0] > self._clock():
                return dict(entry[1], cached=True)
            self._cache.pop(key, None)
            return None

    def _cache_put(self, key: tuple, result: dict) -> None:
        if result.get("ok") and self._config.cache_ttl_seconds > 0:
            with self._lock:
                self._cache[key] = (self._clock() + self._config.cache_ttl_seconds, result)

    def _safe_fetch(self, url: str, proxy_url: Optional[str]) -> HttpResponse | dict:
        # The URL is never put into the error: it can carry the API key.
        try:
            return self._fetch(url, proxy_url, self._config.timeout_seconds)
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            return {"ok": False, "passed": None, "error": f"network_error: {type(reason).__name__}"}

    def check_ip_api(self, ip: Optional[str] = None, proxy_url: Optional[str] = None,
                     wait: bool = False) -> dict:
        """Look up `ip` directly, or the exit IP seen through `proxy_url`."""
        if (ip is None) == (proxy_url is None):
            raise ValueError("pass exactly one of ip or proxy_url")
        if ip is not None:
            cached = self._cache_get(("ip-api", ip))
            if cached:
                return cached
            # The 45/minute limit is counted per caller IP, so it only applies
            # to direct lookups, not to requests leaving through the proxy.
            with self._lock:
                delay = self._ip_api_blocked_until - self._clock()
            if delay > 0:
                if not wait:
                    return {"source": "ip-api.com", "ok": False, "passed": None,
                            "error": "rate_limited", "retry_after_seconds": int(delay) + 1}
                self._sleep(delay)
        query = urllib.parse.quote(ip, safe="") if ip else ""
        url = f"http://ip-api.com/json/{query}?fields={IP_API_FIELDS}"
        response = self._safe_fetch(url, proxy_url)
        if isinstance(response, dict):
            return dict(response, source="ip-api.com")
        if ip is not None:
            remaining = _int_header(response.headers, "x-rl")
            if response.status == 429 or remaining == 0:
                reset = _int_header(response.headers, "x-ttl")
                with self._lock:
                    self._ip_api_blocked_until = self._clock() + (reset if reset is not None else 60)
        result = parse_ip_api(response)
        if result["ok"]:
            self._cache_put(("ip-api", result["ip"]), result)
        return result

    def check_scamalytics(self, ip: str) -> dict:
        config = self._config
        if not config.scamalytics_username or not config.scamalytics_key:
            return {"source": "scamalytics.com", "ok": False, "passed": None,
                    "error": "not_configured: set SCAMALYTICS_USERNAME and SCAMALYTICS_KEY"}
        cached = self._cache_get(("scamalytics", ip))
        if cached:
            return cached
        host = SCAMALYTICS_HOSTS[config.scamalytics_region]
        params = {"key": config.scamalytics_key, "ip": ip}
        if config.scamalytics_test_mode:
            params["test"] = "1"
        username = urllib.parse.quote(config.scamalytics_username, safe="")
        url = f"https://{host}/v3/{username}?{urllib.parse.urlencode(params)}"
        response = self._safe_fetch(url, None)
        if isinstance(response, dict):
            return dict(response, source="scamalytics.com")
        result = parse_scamalytics(response, config.scamalytics_max_score)
        self._cache_put(("scamalytics", ip), result)
        return result

    def check(self, ip: Optional[str] = None, proxy_url: Optional[str] = None,
              wait: bool = False) -> dict:
        ip_api = self.check_ip_api(ip=ip, proxy_url=proxy_url, wait=wait)
        exit_ip = ip_api.get("ip") if ip_api.get("ok") else ip
        if exit_ip:
            scamalytics = self.check_scamalytics(exit_ip)
        else:
            scamalytics = {"source": "scamalytics.com", "ok": False, "passed": None,
                           "error": "skipped: exit IP unknown because the ip-api lookup failed"}
        return {
            "target_type": "ip" if ip is not None else "proxy",
            "ip": exit_ip,
            "passed": overall_verdict(ip_api, scamalytics),
            "ip_api": ip_api,
            "scamalytics": scamalytics,
        }

    def check_target(self, target: str, wait: bool = False) -> dict:
        """`target` is a public IP address or an HTTP proxy. Raises ValueError if neither."""
        try:
            ipaddress.ip_address(target.strip())
        except ValueError:
            return self.check(proxy_url=normalize_proxy(target), wait=wait)
        return self.check(ip=validate_public_ip(target), wait=wait)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Check IPs or HTTP proxies against ip-api.com and Scamalytics.")
    parser.add_argument("targets", nargs="+", help="public IP, or proxy as host:port[:user:pass] / http://...")
    parser.add_argument("--env-file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    args = parser.parse_args(argv)
    load_env_file(args.env_file)
    checker = ProxyChecker(Config.from_env())
    exit_code = 0
    for target in args.targets:
        try:
            result = checker.check_target(target, wait=True)
        except ValueError as error:
            result = {"passed": None, "error": f"invalid_target: {error}"}
        if result.get("passed") is not True:
            exit_code = 1
        print(json.dumps(result, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
