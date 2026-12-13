"""Dashboard page and HTTP JSON API. Standard library only.

GET  /                               hub page (hub.html; the logo lock first when an unlock pattern is set)
GET  /setup.cmd                      PC setup script download, no token needed
GET  /api/health                     no token needed, used as the deploy health check
GET  /api/headers                    parser column names, no token needed
POST /api/headers                    {"headers": [8 strings]} — save column names (token)
GET  /api/ip-api?ip=1.2.3.4          ip-api.com lookup, passed = proxy is false
GET  /api/scamalytics?ip=1.2.3.4     Scamalytics fraud score
GET  /api/proxy-check?ip=1.2.3.4     both
POST /api/proxy-check                {"targets": ["1.2.3.4", "host:port:user:pass", ...]}
GET  /                               with FARM_UNLOCK_PATTERN set: only the logo shell; the dashboard is served by /api/app
GET  /api/app                        the hub page itself (token)
GET  /api/hub/status                 the hub page's numbers: feed to V1, sync from V1, games reporting (token)
POST /api/unlock                     {"pattern": "30112"} -> {"token": ...}; 5 wrong tries lock it for 15 minutes
GET  /api/farm/state                 farm dashboard state (token)
GET  /api/fleet/state                PCs, sessions, 3-shift schedule, roster (token)
POST /api/fleet/hello|report         Violet controller in PC mode (PC_ID >= 1): gets a command and launch ops (token)
GET  /api/fleet/state?v=main|part|manage|group|profiles (&pc=N, &id=N)   one dashboard view; ETag + If-None-Match -> 304, gzip
GET  /api/fleet/export               group layout as JSON: account ids and proxy host:port only (token)
POST /api/fleet/import|pc|roster     dashboard: import account ids (no passwords), PC session counts (token)
POST /api/fleet/proxies|group        proxy host:port list; groups: create / release / fill / replace_proxy ... (token)
POST /api/fleet/cleanup|mark|undo|layout   bulk delete (dry run first), ban marks, one-step undo, layout import (token)
POST /api/fleet/chain                ban chain / attention tab: unhold|hold a group, release_proxy, auto_delete, delete_now|delete_cancel (token)
POST /api/fleet/profiles             existing Violet profiles (game "classic"): preview|apply|retry|undo|clear|cancel a rename / proxy / settings change (token)
POST /api/fleet/items                보유 현황: watch {ids} | unwatch {id} | ko {id, ko} | auto {on} | forget {aid} - which items are counted, their Korean names (token)
POST /api/fleet/hold                 수동 시험: {minutes 0..60} - for that long no game is told to close (not_seated / off_shift / daily_cap); 0 = off (token)
POST /api/fleet/webhook              Discord webhook: set (write-only URL) | clear | test (token)
GET  /api/market                     item prices copied once a day from a public price file (see market.py); ETag + gzip (token)
POST /api/market/refresh             copy the price file now (never closer than 10 minutes to the last request) (token)
POST /api/farm/hello|report          Violet controller (lua/farm_controller.lua) reports, gets the next command (token)
POST /api/farm/account|settings      farm dashboard actions (token)
POST /api/fleet/typist | /api/farm/typist   {"account", "id"?} -> {"typist": {id, base_mean_iki_ms, params}} from typists.json (난수.json): the worker Lua types the character name with it (token)

Every /api/ route except health and the GET of headers requires
"Authorization: Bearer <PROXYCHECK_TOKEN>" when a token is configured. Proxies are
accepted only in the POST body so their credentials never appear in a URL.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import signal
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from farm import FarmStore
from fleet import Fleet, status_sig
from market import Market
from secrets_store import SecretStore
from typist import Typists
from notify import Notifier
from mirror import Mirror, row_for, where_of
from v1sync import V1Sync
from proxycheck import Config, ProxyChecker, load_env_file, validate_public_ip

MAX_TARGETS = 50
MAX_POST_BYTES = 64 * 1024
MAX_LIST_POST_BYTES = 2 * 1024 * 1024      # pasted account / proxy lists (ids and host:port only) can be long
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
PAGE_SECURITY_POLICY = ("default-src 'self'; style-src 'unsafe-inline' https://cdn.jsdelivr.net; font-src https://cdn.jsdelivr.net; "
                        "script-src 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
# jsdelivr: only the Pretendard font stylesheet and its font files. frame-ancestors / X-Frame-Options: the dashboard has buttons that
# stop or start the whole fleet, so it must never be drawn inside another site's frame.
PAGE_HEADERS = {"Content-Security-Policy": PAGE_SECURITY_POLICY, "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}
REQUEST_TIMEOUT_S = 30                     # a client that opens a connection and then sends nothing does not keep a thread for ever

OLD_DEFAULT_HEADERS = ["상품명", "수량", "재고", "용적", "기타1", "기타2", "기타3", "기타4"]
DEFAULT_HEADERS = ["계정 ID", "계정 PW", "이메일 ID", "이메일 PW", "프록시 IP", "프록시 PORT", "프록시 ID", "프록시 PW"]
HEADER_COUNT = len(DEFAULT_HEADERS)
HEADER_MAX_LEN = 40


_ASSETS: dict = {}
# Small images next to server.py, served as they are: the Violet mark (logo.png, favicon), the owner's own symbol (hyeong.png) and the
# two item icons the MESO tab uses. The Dockerfile copies files by name: a new one must be added there too (tests/farm/test_docker.py).
STATIC_IMAGES = {"/logo.png": ("logo.png", "image/png"), "/hyeong.png": ("hyeong.png", "image/png"), "/meso.png": ("meso.png", "image/png"),
                 "/scroll.png": ("scroll.png", "image/png"), "/favicon.png": ("favicon.png", "image/png"), "/favicon.ico": ("favicon.ico", "image/x-icon")}


def _asset(name: str):
    """A small static file next to server.py (read once)."""
    if name not in _ASSETS:
        try:
            with open(os.path.join(PROJECT_DIR, name), "rb") as handle:
                _ASSETS[name] = handle.read()
        except OSError:
            _ASSETS[name] = None
    return _ASSETS[name]


class Unlocker:
    """Hidden unlock: the page only shows the logo until the right click pattern is posted, then the
    server hands out the access token. Failures are counted globally (not per IP, which a proxy header
    could spoof): MAX_FAILS wrong tries lock every attempt for WINDOW seconds."""

    MAX_FAILS = 5
    WINDOW = 15 * 60

    def __init__(self, pattern: str, clock=None) -> None:
        self._pattern = pattern.encode("utf-8")
        self._clock = clock or __import__("time").time
        self._lock = threading.Lock()
        self._fails: list = []

    def attempt(self, supplied) -> str:
        """Return "ok", "bad" or "locked"."""
        with self._lock:
            now = self._clock()
            self._fails = [t for t in self._fails if now - t < self.WINDOW]
            if len(self._fails) >= self.MAX_FAILS:
                return "locked"
            if isinstance(supplied, str) and supplied.isdigit() and hmac.compare_digest(supplied.encode("utf-8"), self._pattern):
                self._fails.clear()
                return "ok"
            self._fails.append(now)
            return "bad"


class HeaderStore:
    """The parser's eight column names, persisted as JSON. Survives restarts only when
    its directory is on a persistent volume; otherwise it resets to the defaults."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._headers = self._read_from_disk()

    def _read_from_disk(self) -> list:
        try:
            with open(self._path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return list(DEFAULT_HEADERS)
        headers = data.get("headers") if isinstance(data, dict) else None
        cleaned = self.validate(headers)
        if cleaned is None or cleaned == OLD_DEFAULT_HEADERS:   # an untouched old default follows the new default
            return list(DEFAULT_HEADERS)
        return cleaned

    @staticmethod
    def validate(headers) -> list | None:
        """Return the cleaned list, or None when the input is not eight usable names."""
        if not isinstance(headers, list) or len(headers) != HEADER_COUNT:
            return None
        cleaned = []
        for item in headers:
            if not isinstance(item, str):
                return None
            name = item.strip()
            if not name or len(name) > HEADER_MAX_LEN:
                return None
            cleaned.append(name)
        return cleaned

    def get(self) -> list:
        with self._lock:
            return list(self._headers)

    def set(self, headers: list) -> None:
        with self._lock:
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"headers": headers}, handle, ensure_ascii=False)
            os.replace(tmp, self._path)  # atomic: a crash mid-write never corrupts the file
            self._headers = list(headers)


FARM_POST_ROUTES = {"/api/farm/hello", "/api/farm/report", "/api/farm/account", "/api/farm/settings", "/api/farm/names"}
FLEET_POST_ROUTES = {"/api/fleet/hello", "/api/fleet/report", "/api/fleet/import", "/api/fleet/pc", "/api/fleet/roster", "/api/fleet/proxies",
                     "/api/fleet/group", "/api/fleet/cleanup", "/api/fleet/mark", "/api/fleet/undo", "/api/fleet/layout", "/api/fleet/web",
                     "/api/fleet/secrets", "/api/fleet/prov", "/api/fleet/pxapply", "/api/fleet/halt", "/api/fleet/force", "/api/fleet/chain", "/api/fleet/webhook", "/api/fleet/secrets/export",
                     "/api/fleet/profiles", "/api/fleet/hold", "/api/fleet/fast", "/api/fleet/swap", "/api/fleet/items"}
TYPIST_ROUTES = {"/api/fleet/typist", "/api/farm/typist"}
AGENT_ROUTES = {"/api/fleet/hello", "/api/fleet/report", "/api/fleet/web", "/api/farm/hello", "/api/farm/report", "/api/fleet/typist", "/api/farm/typist"}
# V1 mode (V1_SYNC=1): the hub is a switchboard between V1 and the Lua / the agent (owner, 2026-12-09). What it relays stays open:
# the games' hello / report, the agent's read and its RACER 전환 test, the typist. Every other route was a control of the hub's own
# (old dashboard: stop, hold, marks, groups, own plan, 집결 / 이전, settings) and is refused then: those are set in V1.
AGENT_FILES = ("dash_agent.pyw", "violet_read.py", "logo.png", "herv.ico")   # what an agent may fetch to update itself (Dockerfile copies them)
_agent_files = None


def agent_files() -> dict:
    """{name: (sha256 hex, bytes)} of agent/ as deployed. Read once: the files of an image never change."""
    global _agent_files
    if _agent_files is None:
        import hashlib
        out = {}
        for name in AGENT_FILES:
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent", name), "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
            out[name] = (hashlib.sha256(data).hexdigest(), data)
        _agent_files = out
    return _agent_files


V1_OPEN_ROUTES = {"/api/fleet/hello", "/api/fleet/report", "/api/fleet/web", "/api/fleet/typist", "/api/farm/typist",
                  "/api/fleet/webhook", "/api/fleet/secrets/export", "/api/fleet/items", "/api/farm/names"}
V1_MODE_ERROR = {"error": "v1_mode", "text": "V1 기준으로 움직이는 중이라 허브에서는 바꿀 수 없어요. V1에서 바꿔 주세요."}
LIST_POST_ROUTES = {"/api/farm/names", "/api/fleet/hello", "/api/fleet/profiles", "/api/fleet/import", "/api/fleet/proxies", "/api/fleet/cleanup", "/api/fleet/mark", "/api/fleet/layout", "/api/fleet/web", "/api/fleet/secrets"}


class CompCheck:
    """COMPONENTS 검사 that V1 asks for (PIT 검사 버튼, V1 /api/all?hub=1 checkReq [{name, a, t}]): the address (A) is checked
    with ip-api.com + Scamalytics one at a time in a background thread, and the short result goes back to V1 in the feed ("checks").
    The address itself is checked, not a connection through it (Violet's COMPONENTS are SOCKS5; urllib speaks HTTP only)."""

    def __init__(self, checker, send) -> None:
        self.checker, self.send = checker, send
        self.q: list = []
        self.seen: dict = {}
        self.lock = threading.Lock()
        self.wake = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def want(self, reqs: list) -> None:
        with self.lock:
            for r in reqs[:2000]:
                if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not isinstance(r.get("a"), str):
                    continue
                key = (r["name"], r.get("t"))
                if self.seen.get(r["name"]) == key:
                    continue
                self.seen[r["name"]] = key
                self.q.append(r)
        if self.q:
            self.wake.set()

    def _loop(self) -> None:
        while True:
            self.wake.wait(5)
            self.wake.clear()
            while True:
                with self.lock:
                    if not self.q:
                        break
                    r = self.q.pop(0)
                self.send([self.one(r)])

    def one(self, r: dict) -> dict:
        out = {"name": r["name"], "t": r.get("t"), "at": int(time.time() * 1000), "passed": None}
        try:
            got = self.checker.check(ip=validate_public_ip(r["a"].strip()), wait=True)
        except ValueError as error:
            return dict(out, error="IP가 아니에요: " + str(error)[:80])
        except Exception as error:      # noqa: BLE001
            return dict(out, error=str(error)[:120])
        ia, sc = got.get("ip_api") or {}, got.get("scamalytics") or {}
        out.update(passed=got.get("passed"), country=ia.get("country_code"), isp=(ia.get("isp") or "")[:60],
                   proxy=ia.get("proxy"), hosting=ia.get("hosting"), score=sc.get("fraud_score"), risk=sc.get("risk"))
        errs = [x.get("error") for x in (ia, sc) if x.get("error") and not str(x.get("error")).startswith("not_configured")]
        if errs:
            out["error"] = ", ".join(str(e)[:60] for e in errs)
        return out


def make_handler(checker: ProxyChecker, allow_origin: str | None, token: str | None, page: bytes,
                 setup_script: bytes | None, headers_store: HeaderStore, farm: FarmStore | None = None,
                 unlock: Unlocker | None = None, shell: bytes | None = None, logo: bytes | None = None,
                 fleet: Fleet | None = None, agent_token: str | None = None, market: Market | None = None,
                 typists: Typists | None = None, mirror: Mirror | None = None, v1sync: V1Sync | None = None):
    def mirror_note(body: dict, fleet_side: bool, hello: bool = False) -> None:
        """The same hello / report goes to the second dashboard as well (mirror.py, off without MIRROR_URL)."""
        if mirror is None or not mirror.on or farm is None:
            return
        try:
            aid = body.get("account") if body.get("account") is not None else body.get("current")
            with farm._lock:
                login, pc = None, None
                if fleet_side and fleet is not None:
                    login = fleet._pc_login(str(aid)) if aid is not None else None
                    raw = body.get("pc")
                    pc = int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else (
                        farm.s["accounts"].get(str(aid), {}).get("pc") if aid is not None else None)
                row = row_for(farm.s, aid, body, login, pc)
                if row and fleet_side and fleet is not None and row["role"] == "worker":
                    row.update(where_of(fleet, login))
                if row and fleet is not None and aid is not None:
                    w = fleet.hold.worth(aid)    # meso + watched items (scrolls ...) in meso -> 점수 in mirror.rename
                    if w:
                        row["meso"], row["itemsMeso"] = w
            mirror.note(row)
        except Exception as exc:       # the mirror must never fail a controller request
            print(f"mirror: {type(exc).__name__}", flush=True)

    def checklist(now_ms: int) -> list:
        """전체 구동 준비: the old dashboard's 시작 전 점검 plus the line to V1. Shows the state only; nothing here starts or stops anything."""
        rows = []
        if mirror is not None or v1sync is not None:
            y = v1sync.status() if v1sync is not None else {"on": False}
            f = mirror.status() if mirror is not None else {"on": False}
            fresh = lambda at, s: bool(at) and time.time() - at < s
            res = y.get("result") or {}
            pv = y.get("preview") if y.get("dry") else None
            if pv:                             # V1_SYNC=dry: V1 is read, nothing is applied
                v = pv["v1"]
                rows.append({"k": "v1in", "ok": False,
                             "text": f"미리보기 (V1_SYNC=dry): V1에 CAR {v['cars']} · COMPONENTS {v['components']} · ENTRY {v['entries']}. "
                                     f"켜면 허브에서 계정 {len(pv['accountsOut'])}개 · 그룹 {len(pv['groupsOut'])}개가 빠져요"})
                rows.append({"k": "plan", "ok": False, "text": f"V1 스케줄 오늘 {v['blocks']}구간 (미리보기라 아직 따르지 않음)"})
            else:
                rows.append({"k": "v1in", "ok": y["on"] and fresh(y.get("lastAt"), 120),
                             "text": (f"V1에서 CAR {res.get('accounts', 0)} · COMPONENTS {res.get('proxies', 0)} · ENTRY {res.get('groups', 0)} 받음"
                                      if y["on"] and fresh(y.get("lastAt"), 120) else "V1에서 받기 꺼짐 (V1_SYNC)" if not y["on"]
                                      else "V1에서 못 받고 있어요" + (f": {y.get('error')}" if y.get("error") else ""))})
                plan = (fleet.v1plan or {}).get("blocks") if fleet is not None else None
                rows.append({"k": "plan", "ok": bool(y["on"] and plan),
                             "text": f"V1 스케줄 받음 (오늘 {len(plan)}구간)" if y["on"] and plan else "V1 스케줄 아직 없음"})
                if y["on"] and res.get("skipped"):
                    rows.append({"k": "v1skip", "ok": False,
                                 "text": f"V1 ENTRY {res['skipped']}개는 허브가 못 받았어요 (CAR 3대 · COMPONENTS · LEAGUE 번호 · 자리 번호 확인): {res.get('skippedNames')}"})
            rows.append({"k": "v1out", "ok": f["on"] and fresh(f.get("lastOk"), 60) and (f.get("sent") or 0) > 0,
                         "text": f"V1로 RACER 송신 확인 ({(f.get('sent') or 0):,}줄)" if f["on"] and fresh(f.get("lastOk"), 60) and f.get("sent")
                                 else "V1로 보내기 꺼짐 (MIRROR_URL)" if not f["on"] else f"V1로 못 보내고 있어요: {f.get('error')}" if f.get("error") else "V1로 보낸 줄이 아직 없어요 (게임 보고를 기다려요)"})
        if fleet is not None:
            with farm._lock:
                rows += fleet._preflight(now_ms)
        return rows

    def hub_status() -> dict:
        """What the hub page shows: is the line to V1 working (both ways), and how many games are reporting."""
        now_ms = int(time.time() * 1000)
        games = {"workers": 0, "towers": 0}
        if fleet is not None:
            with farm._lock:
                for r in fleet.hold.it["last"].values():
                    if now_ms - (r.get("t") or 0) < 3 * 60_000:
                        games["towers" if r.get("role") == "tower" else "workers"] += 1
        return {"now": time.time(), "games": games, "checklist": checklist(now_ms),
                "feed": mirror.status() if mirror is not None else {"on": False},
                "sync": v1sync.status() if v1sync is not None else {"on": False},
                "market": {"items": len(market.s["items"]), "fetchedAt": market.s["fetchedAt"]} if market is not None else None}

    class Handler(BaseHTTPRequestHandler):
        timeout = REQUEST_TIMEOUT_S

        def log_message(self, format, *args):
            pass  # request lines would otherwise be written to stderr

        def _send_bytes(self, status: int, content_type: str, body: bytes, extra: dict | None = None, cache: str = "no-store") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            if allow_origin:
                self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _authorized(self) -> bool:
            if token is None:
                return True
            supplied = self.headers.get("Authorization", "")
            return hmac.compare_digest(supplied.encode("utf-8"), f"Bearer {token}".encode("utf-8"))

        def _is_agent(self) -> bool:
            """The caller holds FARM_AGENT_TOKEN (controllers and the browser agent). That token opens nothing but AGENT_ROUTES."""
            if agent_token is None:
                return False
            supplied = self.headers.get("Authorization", "")
            return hmac.compare_digest(supplied.encode("utf-8"), f"Bearer {agent_token}".encode("utf-8"))

        def _send_state(self, etag: str, body: bytes, packed: bytes | None) -> None:
            """A dashboard view: 304 when the browser already has it, gzip when it accepts it."""
            extra = {"ETag": etag, "X-Now": str(int(time.time() * 1000))}
            if (self.headers.get("If-None-Match") or "").removeprefix("W/") == etag:
                self.send_response(304)
                for name, value in extra.items():
                    self.send_header(name, value)
                self.send_header("Cache-Control", "no-cache")
                if allow_origin:
                    self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.end_headers()
                return
            if packed is not None and "gzip" in self.headers.get("Accept-Encoding", ""):
                extra["Content-Encoding"] = "gzip"
                body = packed
            extra["Vary"] = "Accept-Encoding"
            self._send_bytes(200, "application/json; charset=utf-8", body, extra, cache="no-cache")

        def _read_json_body(self, limit: int = MAX_POST_BYTES):
            """Return the parsed body, or None after already sending the error response."""
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(411, {"error": "Content-Length required"})
                return None
            if not 0 < length <= limit:
                self._send(413, {"error": f"body must be 1..{limit} bytes"})
                return None
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, {"error": "body is not valid JSON"})
                return None

        def do_OPTIONS(self):
            self._send(204 if allow_origin else 404, {})

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/":
                # With an unlock pattern configured the public page is just the logo; the dashboard
                # itself is only served to a caller that already holds the token (/api/app).
                body = shell if unlock is not None and shell is not None else page
                return self._send_bytes(200, "text/html; charset=utf-8", body, PAGE_HEADERS)
            if parsed.path in STATIC_IMAGES:
                name, kind = STATIC_IMAGES[parsed.path]
                data = _asset(name)
                if data:
                    return self._send_bytes(200, kind, data, {"Cache-Control": "public, max-age=3600"})
            if parsed.path == "/api/app":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send_bytes(200, "text/html; charset=utf-8", page, PAGE_HEADERS)
            if parsed.path == "/api/hub/status":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send(200, hub_status())
            if parsed.path == "/setup.cmd" and setup_script is not None:
                # Public on purpose: the script holds no secrets and is fetched on a fresh PC.
                return self._send_bytes(200, "application/octet-stream", setup_script,
                                        {"Content-Disposition": 'attachment; filename="setup.cmd"'})
            if parsed.path == "/api/health":
                pst = farm.persist if farm is not None else {}
                return self._send(200, {"ok": True, "saved": not pst.get("writeError"), "loaded": bool(pst.get("loaded")),
                                        "loadError": bool(pst.get("loadError"))})
            # Column names are plain labels, not secret, so reading them needs no token;
            # the page loads them before the user has entered one.
            if parsed.path == "/api/headers":
                return self._send(200, {"headers": headers_store.get()})
            if parsed.path == "/api/farm/state" and farm is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send(200, farm.public_state())
            if parsed.path == "/api/fleet/state" and fleet is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                q = urllib.parse.parse_qs(parsed.query)
                try:
                    pc_sel = int(q.get("pc", [""])[0])
                except ValueError:
                    pc_sel = None
                try:
                    gid = int(q.get("id", [""])[0])
                except ValueError:
                    gid = None
                view = (q.get("v") or ["main"])[0]
                if view not in ("main", "part", "manage", "group", "attention", "profiles", "wealth", "stats", "all"):
                    return self._send(400, {"error": "unknown view"})
                return self._send_state(*fleet.state_response(view, pc_sel, gid))
            if parsed.path == "/api/market" and market is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send_state(*market.response())
            if parsed.path in ("/api/fleet/agentfiles", "/api/fleet/agentfile"):
                # the agent keeps itself up to date (형 2026-12-13): the files of this deployment's agent/ folder, by name and hash
                if not (self._authorized() or self._is_agent()):
                    return self._send(401, {"error": "unauthorized"})
                if parsed.path == "/api/fleet/agentfiles":
                    return self._send(200, {"files": [{"name": n, "sha": h, "size": len(d)} for n, (h, d) in sorted(agent_files().items())]})
                hit = agent_files().get((urllib.parse.parse_qs(parsed.query).get("name") or [""])[0])
                if hit is None:
                    return self._send(404, {"error": "no such file"})
                return self._send_bytes(200, "application/octet-stream", hit[1])
            if parsed.path == "/api/fleet/agentview" and fleet is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                with farm._lock:
                    out = fleet.agent_view(fleet._now())
                out["sync"] = v1sync.status() if v1sync is not None else {"on": False}
                out["sync"].pop("preview", None)
                return self._send(200, out)
            if parsed.path == "/api/fleet/find" and fleet is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                q = urllib.parse.parse_qs(parsed.query)
                return self._send(200, fleet.find((q.get("target") or [""])[0], (q.get("q") or [""])[0]))
            if parsed.path == "/api/fleet/lookup" and fleet is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send(200, fleet.lookup((urllib.parse.parse_qs(parsed.query).get("q") or [""])[0]))
            if parsed.path == "/api/fleet/export" and fleet is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send(200, fleet.export_layout())
            if parsed.path not in ("/api/ip-api", "/api/scamalytics", "/api/proxy-check"):
                return self._send(404, {"error": "not_found"})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            values = urllib.parse.parse_qs(parsed.query).get("ip", [])
            if len(values) != 1:
                return self._send(400, {"error": "exactly one ip query parameter is required"})
            try:
                ip = validate_public_ip(values[0])
            except ValueError as error:
                return self._send(400, {"error": f"invalid ip: {error}"})
            if parsed.path == "/api/ip-api":
                return self._send(200, checker.check_ip_api(ip=ip))
            if parsed.path == "/api/scamalytics":
                return self._send(200, checker.check_scamalytics(ip))
            return self._send(200, checker.check(ip=ip))

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/unlock" and unlock is not None:
                payload = self._read_json_body()
                if payload is None:
                    return
                outcome = unlock.attempt(payload.get("pattern") if isinstance(payload, dict) else None)
                if outcome == "ok":
                    return self._send(200, {"token": token or ""})
                return self._send(429 if outcome == "locked" else 403, {"error": outcome})
            if path == "/api/market/refresh" and market is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                if self._read_json_body() is None:      # (the body carries nothing, but it is read so the connection ends cleanly)
                    return
                return self._send(200, market.refresh_now())
            if path in TYPIST_ROUTES and typists is not None:
                if not (self._is_agent() or self._authorized()):
                    return self._send(401, {"error": "unauthorized"})
                payload = self._read_json_body()
                if payload is None:
                    return
                out = typists.answer(payload if isinstance(payload, dict) else {})
                return self._send(200 if "typist" in out else 503, out)
            if (path not in ("/api/proxy-check", "/api/headers") and not (farm is not None and path in FARM_POST_ROUTES)
                    and not (fleet is not None and path in FLEET_POST_ROUTES)):
                return self._send(404, {"error": "not_found"})
            agent = path in AGENT_ROUTES and self._is_agent()
            if not agent and not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            trusted = agent or agent_token is None      # with a separate controller token, password-carrying ops go to its holder only
            payload = self._read_json_body(MAX_LIST_POST_BYTES if path in LIST_POST_ROUTES else MAX_POST_BYTES)
            if payload is None:
                return
            v1_mode = fleet is not None and fleet.plan_mode
            if v1_mode and path in ("/api/farm/hello", "/api/farm/report"):
                # a game of the old single-client kind (PC_ID = 0) would get the hub's own picks: in V1 mode it gets none
                return self._send(200, {"cmd": {"action": "idle", "reason": "v1_mode"}})
            if v1_mode and (path in FLEET_POST_ROUTES or path in FARM_POST_ROUTES) and path not in V1_OPEN_ROUTES:
                return self._send(409, V1_MODE_ERROR)
            if path in FLEET_POST_ROUTES:
                if not isinstance(payload, dict):
                    return self._send(400, {"error": "body must be a JSON object"})
                try:
                    if path == "/api/fleet/hello":
                        out = fleet.hello(payload, trusted)
                        mirror_note(payload, True, hello=True)
                        return self._send(200, out)
                    if path == "/api/fleet/report":
                        out = fleet.report(payload, trusted)
                        mirror_note(payload, True)
                        return self._send(200, out)
                    with farm._lock:
                        fleet.touch()
                        if path == "/api/fleet/cleanup":
                            return self._send(200, fleet.cleanup(payload))
                        if path == "/api/fleet/mark":
                            return self._send(200, fleet.mark(payload))
                        if path == "/api/fleet/secrets":
                            return self._send(200, fleet.secrets_import(payload))
                        if path == "/api/fleet/secrets/export":
                            out = fleet.secrets_export(payload, os.environ.get("EXPORT_KEY", "").strip() or None)
                            return self._send(200, out)       # errors travel in the body: the page shows a specific message
                        if path == "/api/fleet/chain":
                            return self._send(200, fleet.chain_action(payload))
                        if path == "/api/fleet/webhook":
                            return self._send(200, fleet.hook_action(payload))
                        if path == "/api/fleet/profiles":
                            return self._send(200, fleet.pm.action(payload))
                        if path == "/api/fleet/force":
                            return self._send(200, fleet.force_set(payload))
                        if path == "/api/fleet/items":
                            return self._send(200, fleet.items_set(payload))
                        if path == "/api/fleet/hold":
                            return self._send(200, fleet.hold_set(payload))
                        if path == "/api/fleet/swap":
                            return self._send(200, fleet.swap_set(payload))
                        if path == "/api/fleet/fast":
                            return self._send(200, fleet.fast_set(payload))
                        if path == "/api/fleet/halt":
                            return self._send(200, fleet.halt_set(payload))
                        if path == "/api/fleet/prov":
                            return self._send(200, fleet.prov_set(payload))
                        if path == "/api/fleet/pxapply":
                            return self._send(200, fleet.pxapply_set(payload))
                        if path == "/api/fleet/web":
                            return self._send(200, fleet.web_sync(payload))
                        if path == "/api/fleet/undo":
                            return self._send(200, fleet.undo(payload))
                        if path == "/api/fleet/layout":
                            return self._send(200, fleet.import_layout(payload))
                        if path == "/api/fleet/import":
                            return self._send(200, fleet.import_roster(payload))
                        if path == "/api/fleet/pc":
                            return self._send(200, fleet.set_pc(payload))
                        if path == "/api/fleet/proxies":
                            return self._send(200, fleet.set_proxy_pool(payload))
                        if path == "/api/fleet/group":
                            return self._send(200, fleet.group_action(payload))
                        return self._send(200, fleet.roster_action(payload))
                except (KeyError, TypeError, ValueError) as error:
                    return self._send(400, {"error": f"bad fleet request: {error}"})
            if path in FARM_POST_ROUTES:
                if not isinstance(payload, dict):
                    return self._send(400, {"error": "body must be a JSON object"})
                try:
                    if path == "/api/farm/hello":
                        out = farm.hello(payload)
                        mirror_note(payload, False)
                        return self._send(200, out)
                    if path == "/api/farm/report":
                        out = farm.report(payload)
                        mirror_note(payload, False)
                        return self._send(200, out)
                    if fleet is not None:
                        fleet.touch()
                    if path == "/api/farm/account":
                        return self._send(200, farm.account_action(payload))
                    if path == "/api/farm/names":
                        return self._send(200, farm.names_set(payload))
                    return self._send(200, farm.update_settings(payload))
                except (KeyError, TypeError, ValueError) as error:
                    return self._send(400, {"error": f"bad farm request: {error}"})
            if path == "/api/headers":
                cleaned = HeaderStore.validate(payload.get("headers") if isinstance(payload, dict) else None)
                if cleaned is None:
                    return self._send(400, {"error": f"headers must be {HEADER_COUNT} names, each 1..{HEADER_MAX_LEN} characters"})
                try:
                    headers_store.set(cleaned)
                except OSError as error:
                    return self._send(500, {"error": f"could not save: {error}"})
                return self._send(200, {"headers": cleaned})
            targets = payload.get("targets") if isinstance(payload, dict) else None
            if (not isinstance(targets, list) or not 0 < len(targets) <= MAX_TARGETS
                    or not all(isinstance(t, str) for t in targets)):
                return self._send(400, {"error": f"targets must be a list of 1..{MAX_TARGETS} strings"})
            results = []
            for target in targets:
                try:
                    # wait=True: a batch sleeps through the ip-api.com limit window instead of failing.
                    results.append(checker.check_target(target, wait=True))
                except ValueError as error:
                    results.append({"passed": None, "error": f"invalid_target: {error}"})
            self._send(200, {"results": results})

    return Handler


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main() -> None:
    load_env_file(os.path.join(PROJECT_DIR, ".env"))
    # A hosting platform that injects PORT expects the service on all interfaces.
    platform_port = os.environ.get("PORT", "").strip()
    host = os.environ.get("PROXYCHECK_HOST", "0.0.0.0" if platform_port else "127.0.0.1")
    port = int(platform_port or os.environ.get("PROXYCHECK_PORT", "8787"))
    allow_origin = os.environ.get("PROXYCHECK_ALLOW_ORIGIN", "").strip() or None
    token = os.environ.get("PROXYCHECK_TOKEN", "").strip() or None
    if token is None and not is_loopback(host):
        sys.exit("PROXYCHECK_TOKEN must be set when listening on a non-loopback address: "
                 "without it anyone with the URL can spend the Scamalytics credits.")
    # Persist saved data (currently the parser column names) here. Point
    # PROXYCHECK_DATA_DIR at a persistent volume so edits survive a redeploy.
    data_dir = os.environ.get("PROXYCHECK_DATA_DIR", "").strip() or PROJECT_DIR
    os.makedirs(data_dir, exist_ok=True)
    headers_store = HeaderStore(os.path.join(data_dir, "headers.json"))
    # The hub page (hub.html) is the page now: the line to V1 and the games reporting, nothing to set here (the old full dashboard is gone:
    # owner, 2026-12-09).
    with open(os.path.join(PROJECT_DIR, "hub.html"), "rb") as handle:
        page = handle.read()
    setup_path = os.path.join(PROJECT_DIR, "setup.cmd")
    setup_script = None
    if os.path.isfile(setup_path):
        with open(setup_path, "rb") as handle:
            setup_script = handle.read()
    shell = logo = unlock = None
    pattern = os.environ.get("FARM_UNLOCK_PATTERN", "").strip()
    if pattern.isdigit() and 3 <= len(pattern) <= 16:
        unlock = Unlocker(pattern)
    for name in ("shell.html", "logo.png"):
        path_ = os.path.join(PROJECT_DIR, name)
        if os.path.isfile(path_):
            with open(path_, "rb") as handle:
                if name == "shell.html":
                    shell = handle.read()
                else:
                    logo = handle.read()
    checker = ProxyChecker(Config.from_env())
    # FARM_MIN_MS exists only so tests can run the 72h / 1-3h timers fast. Leave it unset for real use.
    farm = FarmStore(os.path.join(data_dir, "farm_state.json"), minute_ms=int(os.environ.get("FARM_MIN_MS", "60000")))
    sec_key = os.environ.get("SECRETS_KEY", "").strip() or token
    store = SecretStore(os.path.join(data_dir, "secrets.enc"), sec_key)
    print(f"secrets: ready={store.ready} accounts={len(store.data['accounts'])} proxies={len(store.data['proxies'])}"
          + (f" error={store.error}" if store.error else ""), flush=True)
    fleet = Fleet(farm, store)
    # 전체 중지 (형, 2026-12-13): the server starts no RACER (no Launch to the agent) and closes none (no shift change, no close at a
    # block's end, no stop). Default ON. To give the schedule back to the server: Railway variable HUB_HANDS_OFF=0, then redeploy.
    fleet.hands_off = os.environ.get("HUB_HANDS_OFF", "1").strip().lower() not in ("0", "off", "false", "no")
    print(f"hands off (전체 중지): {fleet.hands_off}", flush=True)
    # Optional second token for the Lua controllers and the browser agent. Without it they use PROXYCHECK_TOKEN (as before). With it,
    # the dashboard token (which the logo unlock hands out) can no longer fetch the create / proxy ops that carry stored passwords.
    agent_token = os.environ.get("FARM_AGENT_TOKEN", "").strip() or None
    if agent_token is not None and (token is None or hmac.compare_digest(agent_token.encode(), token.encode())):
        sys.exit("FARM_AGENT_TOKEN must differ from PROXYCHECK_TOKEN (and needs PROXYCHECK_TOKEN to be set).")
    fleet.agent_token = agent_token is not None
    fleet.hook = Notifier(store, os.environ.get("DISCORD_WEBHOOK_URL", ""))
    print(f"discord webhook: set={fleet.hook.status()['set']}", flush=True)
    print(f"state: loaded={farm.persist['loaded']} saved={not farm.persist['writeError']} "
          f"accounts={len(farm.s['accounts'])} proxies={len(farm.s['proxies'])} "
          f"roster={len(fleet.f.get('roster', []) or [])} groups={len(fleet.f.get('groups', {}) or {})} groupMode={fleet.f.get('groupMode')} seated={sum(1 for sl in fleet.f.get('slots', {}).values() for m in sl['members'] if m)}", flush=True)
    # Item prices: one public price file, copied about once a day (market.py). MARKET_URL="" switches the copying off.
    market = Market(os.path.join(data_dir, "market.json"), os.environ.get("MARKET_URL", "https://maplestory-classic.com/market.json"))
    print(f"market: enabled={bool(market.url)} items={len(market.s['items'])} fetched={market.s['fetchedAt']}", flush=True)

    def market_loop():
        time.sleep(20)                         # not in the very moment the server starts
        while True:
            try:
                if market.tick():
                    print(f"market: copied items={len(market.s['items'])} error={market.s['error'] or '-'}", flush=True)
            except Exception as exc:           # never let the price copy take the thread down
                print(f"market: {type(exc).__name__}", flush=True)
            time.sleep(600)
    threading.Thread(target=market_loop, daemon=True).start()
    fleet.market = market                      # 보유 현황 joins its items with these prices
    farm.echo = True                           # warnings of the hub's event list go to this log as well (farm._log)

    def status_loop():
        # One line a minute: V1's schedule here or not, and what every game was told last and why (fleet.status_line). Read in
        # the Railway log when a RACER did not run: the reason is there, not only in the agent window at that moment.
        last, shown = None, 0.0
        while True:
            time.sleep(60)
            try:
                with farm._lock:
                    line = fleet.status_line(farm._now())
                sig = status_sig(line)
                if sig != last or time.time() - shown >= 600:      # unchanged (its clocks aside): once per 10 minutes
                    print(line[:3000], flush=True)
                    last, shown = sig, time.time()
            except Exception as exc:           # never let the status line take the thread down
                print(f"status: {type(exc).__name__}: {str(exc)[:120]}", flush=True)
    threading.Thread(target=status_loop, daemon=True).start()
    mirror = Mirror.from_env()                 # MIRROR_URL: hello / report go to the second dashboard (H1) as well
    mirror.on_missions = lambda ids: farm.update_settings({"runQuests": ids})   # naming.json 임무 칸 -> 21 run 퀘스트 번호
    print(f"mirror: on={mirror.on}" + (f" every={mirror.every_s:g}s" if mirror.on else ""), flush=True)
    v1sync = V1Sync.from_env(fleet, farm._lock)   # V1_SYNC=1: CAR / COMPONENTS / ENTRY from V1 become accounts / proxies / groups here
    if v1sync.on and not v1sync.dry and mirror.on:   # the agent's ban signals go to V1 as 고장 (never as ban); V1's answer (REPAIR) is read back at once
        fleet.on_ban = mirror.note_faults
        mirror.on_repair = v1sync.kick
        def register_status():
            with farm._lock:
                return fleet.v1_register_status()
        mirror.register_fn = register_status          # ENTRY 등록 progress back to V1 (which CARs have their profile)
        def violet_list():
            with farm._lock:
                return fleet.v1_violet_list()
        mirror.violet_fn = violet_list                # Violet's Proxies addresses: V1 PIT can swap its COMPONENTS to them (형, 2026-12-12)
        def agents_view():
            with farm._lock:
                return fleet.agents_view()
        mirror.agents_fn = agents_view                # V1 AGENT tab: every LEAGUE's agent and its last log lines (형, 2026-12-12)
        def v1_waits():
            with farm._lock:
                return fleet.v1_waits()
        mirror.waits_fn = v1_waits                    # V1 끊김: why a RACER whose turn it is does not report, the hub's facts only (형, 2026-12-13)
        v1sync.on_check = CompCheck(checker, mirror.note_checks).want   # V1 PIT COMPONENTS 검사 버튼: the hub checks, V1 shows
    print(f"v1sync: on={v1sync.on}" + (" dry" if v1sync.dry else "") + (f" every={v1sync.every_s:g}s" if v1sync.on else ""), flush=True)
    server = ThreadingHTTPServer((host, port),
                                 make_handler(checker, allow_origin, token, page, setup_script, headers_store, farm,
                                              unlock, shell, logo, fleet, agent_token, market, Typists(), mirror, v1sync))
    print(f"proxycheck listening on http://{host}:{port}", flush=True)

    def stop(signum, frame):       # a redeploy sends SIGTERM: leave the loop so the last changes are written
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        farm.flush_now()
        mirror.flush()
        server.server_close()


if __name__ == "__main__":
    main()
