"""Small encrypted, write-only store for the server's own secrets (for example the Discord webhook URL).

The file lives in the data directory, Fernet-encrypted, with a key derived from SECRETS_KEY (or, if unset, PROXYCHECK_TOKEN).
A stored value is never returned by any API, never logged and never part of an error text.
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

MAX_VALUE = 400


class SecretStore:
    def __init__(self, path: str, secret: str | None):
        self.path = path
        self._lock = threading.Lock()
        self.data = {"misc": {}}
        self.error: str | None = None          # fatal: no key, no library, or a file that cannot be decrypted (never overwritten)
        self.write_error: str | None = None    # the last write failed; cleared by the next good write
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
        except (InvalidToken, ValueError):
            self.error = "secrets file cannot be decrypted (key changed?)"   # never overwrite it in this state
            return
        misc = data.get("misc") if isinstance(data, dict) else None
        # Only `misc` is kept. Anything else an older version stored in this file is dropped on the next write.
        self.data = {"misc": misc if isinstance(misc, dict) else {}}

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
            self.write_error = f"write failed: {exc.__class__.__name__}"
            return False

    def set_misc(self, key: str, value: str | None) -> bool:
        """Store one secret encrypted. None removes it."""
        if not self.ready:
            return False
        with self._lock:
            if value is None:
                self.data["misc"].pop(key, None)
            else:
                self.data["misc"][key] = str(value)[:MAX_VALUE]
            return self._save()

    def get_misc(self, key: str) -> str | None:
        return self.data["misc"].get(key)
