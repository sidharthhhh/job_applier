"""
engine/atsapply/accounts.py — your accounts on company career sites (Workday and other sites that ask you to sign up).

    accounts = Accounts.for_profile(Config)        # email: CAREER_ACCOUNT_EMAIL, else SMTP_EMAIL, else YOUR_EMAIL
    acct = accounts.get(site) or accounts.create(site)

Every site gets its own strong random password, so a leak on one small company site exposes no other account.
  - Passwords are kept in your system's credential store: Windows Credential Manager (macOS Keychain, Linux Secret
    Service), entry "job-applier career site". Only on a machine without one (e.g. Docker) are they written to the
    accounts file. CAREER_PASSWORD_STORE=file forces the file.
  - profiles/<profile>/career_accounts.json (CAREER_ACCOUNTS_FILE to move it) holds the rest: site, email, status,
    dates. The profiles/ folder is never committed.
Passwords are never logged or printed, and a new one is saved before the form is sent, so a crash can't lose it.
"""

from __future__ import annotations

import json
import os
import secrets
import string
import tempfile
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from engine.core.log import get_logger

log = get_logger("ats_apply")

SERVICE = "job-applier career site"
_SYMBOLS = "!@#$%*-_"      # accepted by every password rule seen (no quotes, spaces or < > &)


def new_password(length: int = 16) -> str:
    """A random password with upper- and lower-case letters, digits and a symbol, starting with a letter."""
    length = max(10, min(int(length or 16), 64))
    rng = secrets.SystemRandom()
    pools = (string.ascii_uppercase, string.ascii_lowercase, string.digits, _SYMBOLS)
    chars = [rng.choice(p) for p in pools] + [rng.choice("".join(pools)) for _ in range(length - len(pools))]
    rng.shuffle(chars)
    first = next(i for i, c in enumerate(chars) if c.isalpha())      # some sites refuse a leading digit / symbol
    chars[0], chars[first] = chars[first], chars[0]
    return "".join(chars)


def site_key(url: str) -> str:
    """The site an account belongs to: its host without "www." (a Workday account is per company: cisco.wd5…)."""
    host = urlparse(url if "//" in str(url) else f"https://{url}").netloc.lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _keyring():
    """The system credential store, or None when there is none usable (no keyring package, or a fail backend)."""
    try:
        import keyring
        from keyring.backends import fail, null

        return None if isinstance(keyring.get_keyring(), fail.Keyring | null.Keyring) else keyring
    except Exception:
        return None


class Accounts:
    """The career-site accounts of one profile."""

    def __init__(self, path: str, email: str, store: str = "auto", namespace: str = ""):
        self.path = path
        self.email = (email or "").strip()
        self.namespace = namespace or os.path.basename(os.path.dirname(os.path.abspath(path))) or "default"
        self._kr = _keyring() if store != "file" else None
        self.store = "credential manager" if self._kr else "file"
        if store == "keyring" and not self._kr:
            log.warning("[ATS Apply] ⚠️  No system credential store here: career-site passwords go to the accounts file")
        self._move_to_keyring()

    @classmethod
    def for_profile(cls, cfg) -> Accounts:
        from engine.core.config import PROFILES_DIR
        from engine.core.paths import resolve_data_path

        own = str(cfg.setting("CAREER_ACCOUNTS_FILE", "") or "").strip()
        profile = cfg.PROFILE_NAME or "default"
        path = resolve_data_path(own) if own else os.path.join(PROFILES_DIR, profile, "career_accounts.json")
        email = (cfg.setting("CAREER_ACCOUNT_EMAIL", "") or getattr(cfg, "SMTP_EMAIL", "")
                 or cfg.setting("YOUR_EMAIL", "") or "")
        store = str(cfg.setting("CAREER_PASSWORD_STORE", "auto") or "auto").strip().lower()
        return cls(path, str(email), store=store, namespace=profile)

    # ── file ──
    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        folder = os.path.dirname(self.path) or "."
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".career_accounts.", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=True)
            os.replace(tmp, self.path)               # never a half-written file
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    # ── passwords ──
    def _user(self, site: str) -> str:
        return f"{self.namespace}:{site_key(site)}"

    def _read_password(self, site: str, acct: dict) -> str:
        if self._kr:
            try:
                return self._kr.get_password(SERVICE, self._user(site)) or acct.get("password") or ""
            except Exception:
                pass
        return acct.get("password") or ""

    def _write_password(self, site: str, acct: dict, password: str) -> None:
        """Into the credential store (the file only keeps where it is), else into the file."""
        if self._kr:
            try:
                self._kr.set_password(SERVICE, self._user(site), password)
                acct.pop("password", None)
                acct["password_in"] = "credential manager"
                return
            except Exception as err:
                log.warning(f"[ATS Apply] ⚠️  Credential store not writable ({type(err).__name__}): password kept in the file")
        acct["password"] = password
        acct["password_in"] = "file"

    def _move_to_keyring(self) -> None:
        """Passwords an older run left in the file move to the credential store."""
        if not self._kr:
            return
        data = self._load()
        moved = False
        for site, acct in data.items():
            if isinstance(acct, dict) and acct.get("password"):
                password = acct["password"]
                self._write_password(site, acct, password)
                moved = moved or "password" not in acct
        if moved:
            self._save(data)

    # ── accounts ──
    def get(self, site: str) -> dict | None:
        """The account for `site` with its password, or None when there is no usable saved password."""
        acct = self._load().get(site_key(site))
        if not isinstance(acct, dict):
            return None
        password = self._read_password(site, acct)
        return {**acct, "password": password} if password else None

    def known(self, site: str) -> dict | None:
        """What is recorded for `site` (no password)."""
        acct = self._load().get(site_key(site))
        return {k: v for k, v in acct.items() if k != "password"} if isinstance(acct, dict) else None

    def create(self, site: str, length: int = 16, url: str = "") -> dict:
        """A new account for `site` (saved now, before the sign-up form is sent)."""
        data = self._load()
        password = new_password(length)
        acct = {"email": self.email, "status": "signing_up", "url": url[:300],
                "created_at": datetime.now(UTC).isoformat(timespec="seconds")}
        self._write_password(site, acct, password)
        data[site_key(site)] = acct
        self._save(data)
        return {**acct, "password": password}

    def new_password_for(self, site: str, length: int = 16, url: str = "") -> dict:
        """A new password for an account that already exists on `site` (a password reset). Saved now."""
        data = self._load()
        key = site_key(site)
        found = data.get(key)
        acct: dict = found if isinstance(found, dict) else {"email": self.email, "url": url[:300]}
        password = new_password(length)
        acct.update(status="resetting", reset_at=datetime.now(UTC).isoformat(timespec="seconds"))
        acct.setdefault("created_at", acct["reset_at"])
        self._write_password(site, acct, password)
        data[key] = acct
        self._save(data)
        return {**acct, "password": password}

    def update(self, site: str, **fields) -> None:
        data = self._load()
        key = site_key(site)
        if key in data:
            data[key].update({k: v for k, v in fields.items() if k != "password"},
                             updated_at=datetime.now(UTC).isoformat(timespec="seconds"))
            self._save(data)

    def all(self) -> dict[str, dict]:
        """Every recorded account (no passwords)."""
        return {site: {k: v for k, v in acct.items() if k != "password"}
                for site, acct in self._load().items() if isinstance(acct, dict)}

    def created_last_day(self) -> int:
        """Accounts created or passwords reset in the last 24 hours (ATS_MAX_NEW_ACCOUNTS_PER_DAY)."""
        since = datetime.now(UTC) - timedelta(days=1)
        n = 0
        for acct in self._load().values():
            for field in ("created_at", "reset_at"):
                try:
                    if datetime.fromisoformat(str(acct.get(field))) >= since:
                        n += 1
                        break
                except (TypeError, ValueError):
                    continue
        return n
