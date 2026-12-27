"""Login + role-based access control (RBAC) for the API.

Roles follow the guide image:
  admin   full dashboard, controls, users, API key
  ops     Ops / Store Manager: live orders and stock alerts only
  analyst read-only charts and reports, cannot change anything
Standard library only: PBKDF2 password hashing, HMAC-signed session tokens, login rate limiting."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

ROLES = {
    "admin": {"label": "Admin", "perms": {"live", "history", "recommendations", "control", "users", "apikey"}},
    "ops": {"label": "Ops / Store Manager", "perms": {"live"}},
    "analyst": {"label": "Analyst (read-only)", "perms": {"live", "history", "recommendations"}},
}
USERNAME = re.compile(r"^[a-z0-9_.-]{3,32}$")


class Locked(Exception):
    """Too many failed logins for this username + address."""


def hash_password(password, iterations=200_000, salt=None):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2${iterations}${salt.hex()}${dk.hex()}"


def verify_password(password, stored):
    try:
        _, iters, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(calc.hex(), dk)
    except (ValueError, AttributeError):
        return False


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Auth:
    def __init__(self, secret=None, ttl=8 * 3600, iterations=200_000, max_fails=5, window=300):
        self.secret = (secret or os.environ.get("PROJECT30_SECRET") or secrets.token_hex(32)).encode()
        self.api_key = os.environ.get("PROJECT30_API_KEY") or secrets.token_urlsafe(24)
        self.ttl, self.iter, self.max_fails, self.window = ttl, iterations, max_fails, window
        self.users, self.revoked, self.fails = {}, set(), {}
        self.lock = threading.Lock()
        self._dummy = hash_password(secrets.token_hex(8), iterations)   # equalises timing for unknown users

    # ---- users
    def add_user(self, username, password, role):
        username = (username or "").strip().lower()
        if not USERNAME.match(username):
            raise ValueError("username must be 3-32 chars: a-z 0-9 _ . -")
        if role not in ROLES:
            raise ValueError("role must be one of: " + ", ".join(ROLES))
        if len(password or "") < 8:
            raise ValueError("password must be at least 8 characters")
        with self.lock:
            if username in self.users:
                raise ValueError("user already exists")
            self.users[username] = {"hash": hash_password(password, self.iter), "role": role}

    def delete_user(self, username):
        with self.lock:
            u = self.users.get(username)
            if not u:
                raise ValueError("no such user")
            if u["role"] == "admin" and sum(1 for x in self.users.values() if x["role"] == "admin") == 1:
                raise ValueError("cannot delete the last admin")
            del self.users[username]

    def list_users(self):
        with self.lock:
            return [{"username": n, "role": u["role"], "label": ROLES[u["role"]]["label"]} for n, u in sorted(self.users.items())]

    # ---- login / tokens
    def login(self, username, password, ip="?"):
        key = ((username or "").strip().lower(), ip)
        now = time.time()
        with self.lock:
            recent = [t for t in self.fails.get(key, []) if now - t < self.window]
            self.fails[key] = recent
            if len(recent) >= self.max_fails:
                raise Locked()
            user = self.users.get(key[0])
        ok = verify_password(password or "", user["hash"] if user else self._dummy)
        if not (ok and user):
            with self.lock:
                self.fails[key].append(now)
            return None
        with self.lock:
            self.fails.pop(key, None)
        return self.make_token(key[0])

    def make_token(self, username):
        payload = {"u": username, "exp": int(time.time() + self.ttl), "j": secrets.token_hex(8)}
        body = _b64(json.dumps(payload).encode())
        return body + "." + _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())

    def read_token(self, token):
        """Returns {"username", "role", "jti"} or None. Role is re-read from the store, so role changes apply at once."""
        try:
            body, sig = token.split(".")
            good = hmac.new(self.secret, body.encode(), hashlib.sha256).digest()
            if not hmac.compare_digest(good, _unb64(sig)):
                return None
            p = json.loads(_unb64(body))
            if p["exp"] < time.time() or p["j"] in self.revoked:
                return None
            with self.lock:
                u = self.users.get(p["u"])
            return {"username": p["u"], "role": u["role"], "jti": p["j"]} if u else None
        except (ValueError, KeyError, AttributeError, TypeError):
            return None

    def revoke(self, token):
        u = self.read_token(token)
        if u:
            self.revoked.add(u["jti"])

    def can(self, user, perm):
        return bool(user) and perm in ROLES[user["role"]]["perms"]
