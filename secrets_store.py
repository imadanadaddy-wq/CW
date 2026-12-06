"""Encrypted, write-only store for account and proxy credentials (option B).

Passwords live ONLY in this store: a separate file next to farm_state.json, Fernet-encrypted, key derived from
SECRETS_KEY (or, if unset, PROXYCHECK_TOKEN). They are never put in farm_state.json, undo snapshots, layout exports,
logs or any GET response. The only way out is `account_credentials()` / `proxy_credentials()`, which fleet.py uses
to build a `create` op for the Lua controller over the token-protected API.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:          # the image installs it; without it the store stays disabled (fail closed)
    Fernet = None
    InvalidToken = Exception

MAX_FIELD = 200


def _s(v) -> str:
    return str(v if v is not None else "").strip()[:MAX_FIELD]


class SecretStore:
    def __init__(self, path: str, secret: str | None):
        self.path = path
        self._lock = threading.Lock()
        self.data = {"accounts": {}, "proxies": {}, "misc": {}}     # misc: other secrets (the Discord webhook URL)
        self.error: str | None = None          # fatal: no key, no library, or a file that cannot be decrypted (never overwritten)
        self.write_error: str | None = None    # the last write failed (full / read-only volume); cleared by the next good write
        self._fernet = None
        if not secret:
            self.error = "no SECRETS_KEY / PROXYCHECK_TOKEN"
        elif Fernet is None:
            self.error = "cryptography not installed"
        else:
            key = base64.urlsafe_b64encode(hashlib.sha256(("dash-secrets|" + secret).encode()).digest())
            self._fernet = Fernet(key)
            self._load()

    @property
    def ready(self) -> bool:
        return self._fernet is not None and self.error is None

    def _load(self) -> None:
        try:
            with open(self.path, "rb") as fh:
                raw = fh.read()
        except FileNotFoundError:
            return
        except OSError as exc:
            self.error = f"read failed: {exc.__class__.__name__}"
            return
        try:
            data = json.loads(self._fernet.decrypt(raw))
            if isinstance(data.get("accounts"), dict) and isinstance(data.get("proxies"), dict):
                if not isinstance(data.get("misc"), dict):
                    data["misc"] = {}          # a file written before `misc` existed
                self.data = data
        except (InvalidToken, ValueError):
            self.error = "secrets file cannot be decrypted (key changed?)"   # never overwrite it in this state

    def _save(self) -> bool:
        if not self.ready:
            return False
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "wb") as fh:
                fh.write(self._fernet.encrypt(json.dumps(self.data).encode()))
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self.write_error = None
            return True
        except OSError as exc:
            self.write_error = f"write failed: {exc.__class__.__name__}"      # not fatal: the next write may work again
            return False

    # ---- write
    def put(self, accounts: list, proxies: list) -> dict:
        if not self.ready:
            return {"error": "secret store unavailable: " + (self.error or "?")}
        with self._lock:
            na = npx = 0
            for a in accounts:
                login = _s(a.get("id"))
                if not login or not _s(a.get("pw")):
                    continue
                self.data["accounts"][login] = {"pw": _s(a.get("pw")), "og": _s(a.get("og")), "ogpw": _s(a.get("ogpw"))}
                na += 1
            for p in proxies:
                label = _s(p.get("label"))
                if not label:
                    continue
                if label in self.data["proxies"] and not _s(p.get("user")) and not _s(p.get("pw")):
                    continue                 # a bare IP:PORT line must not wipe a stored proxy login
                self.data["proxies"][label] = {"user": _s(p.get("user")), "pw": _s(p.get("pw"))}
                npx += 1
            if not self._save():
                return {"error": "secret store write failed: " + (self.write_error or "?")}
        return {"ok": True, "accounts": na, "proxies": npx}

    def forget(self, logins=None, labels=None) -> None:
        with self._lock:
            for l in logins or []:
                self.data["accounts"].pop(l, None)
            for l in labels or []:
                self.data["proxies"].pop(l, None)
            self._save()

    def set_misc(self, key: str, value: str | None) -> bool:
        """Another secret kept encrypted (the Discord webhook URL). None removes it."""
        if not self.ready:
            return False
        with self._lock:
            if value is None:
                self.data["misc"].pop(key, None)
            else:
                self.data["misc"][key] = str(value)[:400]
            return self._save()

    def get_misc(self, key: str) -> str | None:
        return self.data["misc"].get(key)

    # ---- read (server-internal only)
    def account_credentials(self, login: str) -> dict | None:
        return self.data["accounts"].get(login)

    def proxy_credentials(self, label: str) -> dict | None:
        return self.data["proxies"].get(label)

    def counts(self) -> dict:
        return {"ready": self.ready, "error": self.error or self.write_error, "accounts": len(self.data["accounts"]),
                "proxies": len(self.data["proxies"])}
