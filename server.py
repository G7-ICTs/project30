"""Local HTTP API + dashboard.
  python -m ecom.server --port 8000                 # login required (random passwords printed at start)
  python -m ecom.server --port 8000 --demo-users    # fixed demo accounts, local demos only
  python -m ecom.server --port 8000 --no-auth       # prototype/demo mode: no login, everyone is admin"""
import argparse
import hmac
import json
import os
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .auth import ROLES, Auth, Locked
from .hotpath import HotStore
from .recommender import Recommender
from .schema import validate
from .simulator import generate

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COOKIE = "p30_session"
lock = threading.Lock()
hot, rec, state = HotStore(), Recommender(), {"sim": True, "fail": 0.03}
AUTH = None      # None = demo mode (no login)


def sim_loop():
    i = 0
    while True:
        if state["sim"]:
            i += 1
            evs = generate(15, seed=1000 + i, span_s=3, start=time.time() - 3, n_users=2000,
                           gap=(0.05, 0.25), buy_delay=(0.3, 1.0), fail_rate=state["fail"])
            with lock:
                for e in evs:
                    hot.process(e)
        time.sleep(0.5)


def refit_loop():
    while True:
        time.sleep(5)
        with lock:
            ui = {u: dict(v) for u, v in hot.user_items.items()}
            args = (ui, {u: set(v) for u, v in hot.bought.items()}, hot.sales.copy(),
                    dict(hot.category_of), {u: list(v) for u, v in hot.recent.items()})
        rec.fit_items(*args)


def role_view(snapshot, role):
    """Server-side data minimisation: ops sees orders and alerts, not revenue figures."""
    if role != "ops":
        return snapshot
    s = dict(snapshot)
    s["kpis"] = dict(s["kpis"], revenue=None)
    for k in ("revenue_series", "revenue_by_category", "slices"):
        s.pop(k, None)
    return s


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if ctype == "application/json":
            self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def token(self):
        m = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        return m.value if m else None

    def user(self):
        if AUTH is None:
            return {"username": "demo", "role": "admin"}
        t = self.token()
        return AUTH.read_token(t) if t else None

    def need(self, perm):
        u = self.user()
        if not u:
            self.send(401, {"error": "login required"})
            return None
        if AUTH is not None and not AUTH.can(u, perm):
            self.send(403, {"error": "forbidden", "needs": perm})
            return None
        return u

    def body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n > 1_000_000:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def csrf_ok(self):                      # custom header: browsers cannot add it cross-site without CORS
        return AUTH is None or self.headers.get("X-Requested-With") == "p30"

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        u = urlparse(self.path)
        dist = os.path.join(HERE, "frontend", "dist")           # React build, if present
        if u.path == "/":
            page = os.path.join(dist, "index.html")
            if not os.path.exists(page):
                page = os.path.join(HERE, "dashboard", "index.html")   # plain-JS fallback
            with open(page, "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if u.path.startswith("/assets/") and os.path.isdir(dist):
            full = os.path.realpath(os.path.join(dist, u.path.lstrip("/")))
            if full.startswith(os.path.realpath(dist) + os.sep) and os.path.isfile(full):
                kind = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}.get(os.path.splitext(full)[1], "application/octet-stream")
                with open(full, "rb") as f:
                    return self.send(200, f.read(), kind)
        if u.path == "/auth/me":
            me = self.user()
            if not me:
                return self.send(401, {"error": "login required"})
            r = ROLES[me["role"]]
            return self.send(200, {"username": me["username"], "role": me["role"], "label": r["label"],
                                   "permissions": sorted(r["perms"]), "auth": AUTH is not None})
        if u.path == "/analytics/live":
            me = self.need("live")
            if me:
                with lock:
                    snap = dict(hot.snapshot(), simulator=state["sim"], incident=state["fail"] > 0.1)
                return self.send(200, role_view(snap, me["role"]))
            return
        if u.path == "/analytics/history":
            if self.need("history"):
                with lock:
                    return self.send(200, hot.history())
            return
        if u.path.startswith("/recommendations/"):
            if not self.need("recommendations"):
                return
            uid, k = u.path.rsplit("/", 1)[1], min(50, int(parse_qs(u.query).get("k", ["10"])[0]))
            with lock:
                tr, recent = hot.trending(15), list(hot.recent.get(uid, []))
            items = rec.recommend(uid, k, recent=recent, trending=tr)
            for it in items:
                it["category"] = rec.category_of.get(it["product_id"])
            return self.send(200, {"user_id": uid, "items": items})
        if u.path == "/admin/users":
            if self.need("users"):
                return self.send(200, AUTH.list_users() if AUTH else [])
            return
        if u.path == "/admin/api-key":
            if self.need("apikey"):
                return self.send(200, {"api_key": AUTH.api_key if AUTH else None})
            return
        self.send(404, {"error": "not found"})

    # ----------------------------------------------------------------- POST
    def do_POST(self):
        if self.path == "/events":            # machine clients: API key instead of a login cookie
            if AUTH is not None and not hmac.compare_digest(self.headers.get("X-API-Key", ""), AUTH.api_key):
                return self.send(401, {"error": "invalid API key"})
            try:
                body = self.body()
            except ValueError:
                return self.send(400, {"error": "bad json"})
            items = body if isinstance(body, list) else [body]
            errs = [validate(e) for e in items]
            with lock:
                for e, er in zip(items, errs):
                    if not er:
                        hot.process(e)
            bad = [x for x in errs if x]
            return self.send(400 if len(bad) == len(items) else 207 if bad else 202, {"errors": bad})
        if not self.csrf_ok():
            return self.send(403, {"error": "missing X-Requested-With header"})
        if self.path == "/auth/login":
            if AUTH is None:
                return self.send(200, {"username": "demo", "role": "admin", "auth": False})
            try:
                b = self.body()
                token = AUTH.login(b.get("username"), b.get("password"), self.client_address[0])
            except Locked:
                return self.send(429, {"error": "too many failed attempts, try again in a few minutes"})
            except (ValueError, AttributeError):
                return self.send(400, {"error": "bad request"})
            if not token:
                return self.send(401, {"error": "invalid username or password"})
            cookie = f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={AUTH.ttl}"
            me = AUTH.read_token(token)
            return self.send(200, {"username": me["username"], "role": me["role"]}, headers={"Set-Cookie": cookie})
        if self.path == "/auth/logout":
            if AUTH and self.token():
                AUTH.revoke(self.token())
            return self.send(200, {"ok": True}, headers={"Set-Cookie": f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
        if self.path in ("/simulator/on", "/simulator/off"):
            if self.need("control"):
                state["sim"] = self.path.endswith("on")
                return self.send(200, {"simulator": state["sim"]})
            return
        if self.path in ("/simulator/incident/on", "/simulator/incident/off"):
            if self.need("control"):
                state["fail"] = 0.45 if self.path.endswith("on") else 0.03   # payment-provider outage demo
                return self.send(200, {"payment_failure_rate": state["fail"]})
            return
        if self.path == "/admin/reset":
            if self.need("control"):
                with lock:
                    hot.reset()
                rec.__init__()
                return self.send(200, {"reset": True})
            return
        if self.path == "/simulator/burst":
            if self.need("control"):
                evs = generate(200, seed=int(time.time()), span_s=3, start=time.time() - 3,
                               gap=(0.05, 0.25), buy_delay=(0.3, 1.0), fail_rate=state["fail"])
                with lock:
                    for e in evs:
                        hot.process(e)
                return self.send(200, {"burst_events": len(evs)})
            return
        if self.path == "/admin/users":
            if self.need("users") and AUTH:
                try:
                    b = self.body()
                    AUTH.add_user(b.get("username"), b.get("password"), b.get("role"))
                except (ValueError, AttributeError) as e:
                    return self.send(400, {"error": str(e)})
                return self.send(201, AUTH.list_users())
            return
        self.send(404, {"error": "not found"})

    def do_DELETE(self):
        if not self.csrf_ok():
            return self.send(403, {"error": "missing X-Requested-With header"})
        if self.path.startswith("/admin/users/"):
            me = self.need("users")
            if me and AUTH:
                name = self.path.rsplit("/", 1)[1]
                if name == me["username"]:
                    return self.send(400, {"error": "you cannot delete your own account"})
                try:
                    AUTH.delete_user(name)
                except ValueError as e:
                    return self.send(400, {"error": str(e)})
                return self.send(200, AUTH.list_users())
            return
        self.send(404, {"error": "not found"})


def build_server(port=8000, auth=None, host="127.0.0.1"):
    global AUTH
    AUTH = auth
    return ThreadingHTTPServer((host, port), H)


def seed_users(auth, demo):
    if demo:
        creds = {"admin": ("admin12345", "admin"), "ops": ("ops12345", "ops"), "analyst": ("analyst12345", "analyst")}
    else:
        creds = {n: (secrets.token_urlsafe(9), r) for n, r in (("admin", "admin"), ("ops", "ops"), ("analyst", "analyst"))}
    for name, (pw, role) in creds.items():
        auth.add_user(name, pw, role)
    return {n: pw for n, (pw, _) in creds.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 only behind HTTPS on a trusted network")
    ap.add_argument("--no-auth", action="store_true", help="prototype/demo mode: no login, everyone is admin")
    ap.add_argument("--demo-users", action="store_true", help="fixed weak demo passwords (local demos only)")
    a = ap.parse_args()
    auth = None if a.no_auth else Auth()
    with lock:
        hot.count_rates = False
        for e in generate(300, seed=1, span_s=600, start=time.time() - 900):
            hot.process(e)
        hot.count_rates = True
    for fn in (sim_loop, refit_loop):
        threading.Thread(target=fn, daemon=True).start()
    srv = build_server(a.port, auth, a.host)
    if auth is None:
        print("NO-AUTH demo mode: anyone who can reach this port is admin.")
    else:
        pws = seed_users(auth, a.demo_users)
        print("Sign in with:")
        for n, pw in pws.items():
            print(f"  {n:8s} {pw:14s} ({ROLES[n]['label']})")
        print("Ingest API key (header X-API-Key):", auth.api_key)
    print(f"Dashboard: http://localhost:{a.port}/")
    srv.serve_forever()


if __name__ == "__main__":
    main()
