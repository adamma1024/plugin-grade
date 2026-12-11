"""OAuth 2.1 for the local MCP server, as the MCP authorization spec describes.

The page (or any MCP client) finds the server's metadata (RFC 9728, RFC 8414), registers itself
(RFC 7591), sends the user to the consent page with PKCE (S256), and trades the code for tokens.
Consent is tied to the user's Codex login: the page shows the account Codex is signed in to, and
a token stops working when Codex signs out or switches account. If Codex is signed out, the page
offers `codex login`, Codex's own ChatGPT sign-in.

Only redirect addresses on allowed origins (loopback, plus `--origin`) can be registered, so no
other site can receive a code. Tokens are random strings; only their SHA-256 is stored, in
`$PGRADE_STATE_DIR/oauth.json` (default ~/.plugin-grade), mode 0600.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from .codexenv import CodexError, find_codex, user_codex_home

ACCESS_TTL = 3600
REFRESH_TTL = 30 * 24 * 3600
CODE_TTL = 120
REQUEST_TTL = 600
REUSE_GRACE = 60          # seconds a rotated refresh token may come back once (two tabs refreshing together)
CLIENT_IDLE = 24 * 3600   # a registered client with no live tokens is forgotten after this
MAX_CLIENTS = 500
MAX_REQUESTS = 200
# RFC 3986 characters only, so a redirect address can never smuggle text into a CSP or a Location header
URI_CHARS = re.compile(r"[A-Za-z0-9\-._~:/?\[\]@!$&'()*+,;=%]+")
SCOPE = "grade"
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def state_dir() -> Path:
    return Path(os.environ.get("PGRADE_STATE_DIR") or Path.home() / ".plugin-grade")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class OAuthError(Exception):
    def __init__(self, error: str, description: str, status: int = 400):
        super().__init__(description)
        self.error, self.description, self.status = error, description, status

    def body(self) -> dict:
        return {"error": self.error, "error_description": self.description}


# --------------------------------------------------------------------------- the Codex account
class CodexAccount:
    """Who Codex is signed in as, read from auth.json (cached by mtime). Token values are never kept."""

    def __init__(self):
        self._cache: tuple[float, dict] | None = None
        self.login_proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def current(self) -> dict:
        f = user_codex_home() / "auth.json"
        try:
            mtime = f.stat().st_mtime
        except OSError:
            return {"signed_in": False}
        if self._cache and self._cache[0] == mtime:
            return self._cache[1]
        info = self._read(f)
        if info.get("unreadable"):  # Codex may be rewriting the file; one more look before believing it
            time.sleep(0.05)
            info = self._read(f)
        else:
            self._cache = (mtime, info)
        return info

    @staticmethod
    def _read(f: Path) -> dict:
        """signed_in, or unreadable (a broken or half-written file: neither signed in nor a different account)."""
        try:
            data = json.loads(f.read_text())
        except OSError:
            return {"signed_in": False}
        except ValueError:
            return {"signed_in": False, "unreadable": True}
        if not isinstance(data, dict):
            return {"signed_in": False, "unreadable": True}
        tokens = data.get("tokens") or {}
        if not isinstance(tokens, dict):
            return {"signed_in": False, "unreadable": True}
        if tokens.get("id_token") is not None:
            if not isinstance(tokens["id_token"], str):
                return {"signed_in": False, "unreadable": True}
            try:
                part = tokens["id_token"].split(".")[1]
                claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            except (IndexError, ValueError):
                claims = {}
            if not isinstance(claims, dict):
                claims = {}
            auth = claims.get("https://api.openai.com/auth") or {}
            if not isinstance(auth, dict):
                auth = {}
            account = auth.get("chatgpt_account_id") or tokens.get("account_id") or ""
            user = claims.get("sub") or auth.get("chatgpt_user_id") or ""
            if not (account or user):
                return {"signed_in": False}
            return {"signed_in": True, "mode": "ChatGPT", "email": claims.get("email") or "",
                    "name": claims.get("name") or "", "plan": auth.get("chatgpt_plan_type") or "",
                    "key": _hash(f"chatgpt:{account}:{user}")}
        key = data.get("OPENAI_API_KEY")
        if isinstance(key, str) and key:
            return {"signed_in": True, "mode": "API key", "email": "", "name": "", "plan": "",
                    "key": _hash("apikey:" + key)}
        return {"signed_in": False}

    def start_login(self) -> str:
        """Run `codex login`: Codex opens ChatGPT's sign-in page and saves the login itself."""
        with self.lock:
            if self.login_proc and self.login_proc.poll() is None:
                return "already waiting for the ChatGPT sign-in in your browser"
            try:
                codex = find_codex()
            except CodexError as e:
                raise OAuthError("server_error", str(e), 500) from e
            self.login_proc = subprocess.Popen([codex, "login"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL, start_new_session=True)
            return "Codex opened the ChatGPT sign-in page in your browser"


# --------------------------------------------------------------------------- storage
class Store:
    """Registered clients and token hashes, kept across restarts."""

    def __init__(self, path: Path | None = None):
        self.path = path or state_dir() / "oauth.json"
        self.lock = threading.RLock()
        # tokens: live token hashes; used: rotated-away refresh tokens, to catch a stolen copy coming back
        # devices: paired browsers (hash of the cookie secret)
        self.data = {"clients": {}, "tokens": {}, "used": {}, "devices": {}}
        try:
            loaded = json.loads(self.path.read_text())
            if isinstance(loaded, dict):
                for k in self.data:
                    self.data[k] = loaded.get(k) or {}
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        with self.lock:
            now = time.time()
            for k in ("tokens", "used"):
                self.data[k] = {h: v for h, v in self.data[k].items() if v.get("exp", 0) > now}
            # regression (review): every fresh sign-in registers a client; forget idle ones and cap the rest.
            live = {v.get("client") for v in self.data["tokens"].values()}
            clients = {c: v for c, v in self.data["clients"].items()
                       if c in live or v.get("created", 0) > now - CLIENT_IDLE}
            if len(clients) > MAX_CLIENTS:
                keep = sorted(clients, key=lambda c: (c in live, clients[c].get("created", 0)))[-MAX_CLIENTS:]
                clients = {c: clients[c] for c in keep}
            self.data["clients"] = clients
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.path.with_name(f".oauth.{secrets.token_hex(4)}.json")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump(self.data, fh, indent=1)
            os.replace(tmp, self.path)

    def client(self, client_id) -> dict | None:
        return self.data["clients"].get(client_id) if isinstance(client_id, str) else None

    def token(self, raw: str, kind: str) -> dict | None:
        rec = self.data["tokens"].get(_hash(raw))
        if not rec or rec.get("kind") != kind or rec.get("exp", 0) <= time.time():
            return None
        return rec

    def issue(self, client_id: str, account: str, family: str | None = None) -> dict:
        family = family or secrets.token_hex(8)
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = time.time()
        with self.lock:
            self.data["tokens"][_hash(access)] = {"kind": "access", "client": client_id, "account": account,
                                                  "family": family, "exp": now + ACCESS_TTL}
            self.data["tokens"][_hash(refresh)] = {"kind": "refresh", "client": client_id, "account": account,
                                                   "family": family, "exp": now + REFRESH_TTL}
            self.save()
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL,
                "refresh_token": refresh, "scope": SCOPE}

    def revoke_family(self, family: str) -> None:
        with self.lock:
            self.data["tokens"] = {k: v for k, v in self.data["tokens"].items() if v.get("family") != family}
            self.data["used"] = {k: v for k, v in self.data["used"].items() if v.get("family") != family}
            self.save()


# --------------------------------------------------------------------------- the authorization server
class OAuth:
    def __init__(self, origin_allowed, store: Store | None = None, account: CodexAccount | None = None,
                 roots: list[Path] | None = None):
        self.origin_allowed = origin_allowed      # (origin: str) -> bool, the same rule as CORS
        self.roots = [str(r) for r in roots or []]
        self.store = store or Store()
        self.account = account or CodexAccount()
        self.requests: dict[str, dict] = {}       # consent pages waiting for a decision
        self.codes: dict[str, dict] = {}          # authorization codes waiting for /token
        self.lock = threading.Lock()

    # -- metadata
    @staticmethod
    def resource_metadata(base: str) -> dict:
        return {"resource": f"{base}/mcp", "authorization_servers": [base], "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"], "resource_name": "plugin-grade on this computer"}

    @staticmethod
    def server_metadata(base: str) -> dict:
        return {"issuer": base, "authorization_endpoint": f"{base}/authorize", "token_endpoint": f"{base}/token",
                "registration_endpoint": f"{base}/register", "revocation_endpoint": f"{base}/revoke",
                "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
                "revocation_endpoint_auth_methods_supported": ["none"], "scopes_supported": [SCOPE],
                "authorization_response_iss_parameter_supported": True}

    # -- registration (RFC 7591)
    def _redirect_ok(self, uri) -> bool:
        if not isinstance(uri, str) or len(uri) > 2000 or not URI_CHARS.fullmatch(uri):
            return False
        u = urlsplit(uri)
        if u.scheme not in ("http", "https") or not u.hostname or u.fragment or u.username or u.password:
            return False
        try:
            port = u.port
        except ValueError:
            return False
        if u.hostname in LOOPBACK:
            return True
        return self.origin_allowed(f"{u.scheme}://{u.hostname}" + (f":{port}" if port else ""))

    @staticmethod
    def origin_of(uri: str) -> str:
        """scheme://host[:port], rebuilt from parsed parts (never copied from the raw string)."""
        u = urlsplit(uri)
        host = f"[{u.hostname}]" if u.hostname and ":" in u.hostname else u.hostname
        return f"{u.scheme}://{host}" + (f":{u.port}" if u.port else "")

    # -- paired browsers
    def new_device(self) -> str:
        raw = secrets.token_urlsafe(32)
        with self.store.lock:
            self.store.data["devices"][_hash(raw)] = {"created": int(time.time())}
            self.store.save()
        return raw

    def device_ok(self, raw: str | None) -> bool:
        return bool(raw) and _hash(raw) in self.store.data["devices"]

    def register(self, meta) -> dict:
        if not isinstance(meta, dict):
            raise OAuthError("invalid_client_metadata", "send the client metadata as a JSON object")
        uris = meta.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > 10:
            raise OAuthError("invalid_redirect_uri", "redirect_uris: one to ten addresses")
        bad = [u for u in uris if not self._redirect_ok(u)]
        if bad:
            raise OAuthError("invalid_redirect_uri", f"{bad[0]!r} is not on this computer or an allowed origin "
                             "(start `pgrade serve --origin <site>` to allow a hosted page)")
        method = meta.get("token_endpoint_auth_method", "none")
        if method != "none":
            raise OAuthError("invalid_client_metadata", "token_endpoint_auth_method: only 'none' (public clients, PKCE)")
        client_id = "pg_" + secrets.token_urlsafe(16)
        name = str(meta.get("client_name") or "an MCP client")[:80]
        rec = {"client_name": name, "redirect_uris": uris, "created": int(time.time())}
        with self.store.lock:
            self.store.data["clients"][client_id] = rec
            self.store.save()
        return {"client_id": client_id, "client_id_issued_at": rec["created"], "client_name": name,
                "redirect_uris": uris, "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": SCOPE}

    # -- consent
    def _out(self, status: int, page: str, redirect_origin: str | None = None) -> tuple[int, str, dict]:
        nonce = secrets.token_urlsafe(16)
        return status, page.replace("__NONCE__", nonce), {"Content-Security-Policy": self.consent_csp(redirect_origin, nonce),
                                                           "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"}

    def authorize(self, q: dict, base: str, paired: bool = False) -> tuple[int, str, dict]:
        """GET /authorize: (status, html, headers). Errors before the redirect address is trusted never redirect."""
        client = self.store.client(q.get("client_id"))
        if not client:
            return self._out(400, self._page("Unknown app", "<p>This app is not registered with plugin-grade. Go back and connect again.</p>"))
        redirect = q.get("redirect_uri") or (client["redirect_uris"][0] if len(client["redirect_uris"]) == 1 else "")
        if redirect not in client["redirect_uris"]:
            return self._out(400, self._page("Wrong return address", "<p>The return address does not match the app's registration.</p>"))

        def back(error, desc):
            return 302, "", {"Location": self._with_query(redirect, {"error": error, "error_description": desc,
                                                                     "state": q.get("state"), "iss": base})}

        if q.get("response_type") != "code":
            return back("unsupported_response_type", "only response_type=code")
        if q.get("code_challenge_method") != "S256" or not 43 <= len(q.get("code_challenge") or "") <= 128:
            return back("invalid_request", "PKCE with code_challenge_method=S256 is required")
        resource = q.get("resource")
        if resource and resource.rstrip("/") != f"{base}/mcp":
            return back("invalid_target", f"resource must be {base}/mcp")
        req_id = secrets.token_urlsafe(24)
        with self.lock:
            now = time.time()
            self.requests = {k: v for k, v in self.requests.items() if v["exp"] > now}
            while len(self.requests) >= MAX_REQUESTS:
                self.requests.pop(next(iter(self.requests)))
            self.requests[req_id] = {"client": q["client_id"], "redirect": redirect, "state": q.get("state"),
                                     "challenge": q["code_challenge"], "resource": f"{base}/mcp",
                                     "exp": now + REQUEST_TTL, "base": base}
        origin = self.origin_of(redirect)
        return self._out(200, self._consent(req_id, client, origin, base, paired), origin)

    def decide(self, form: dict) -> tuple[int, str, dict]:
        """POST /authorize from the consent page. The caller has already checked the Origin is this server."""
        with self.lock:
            req = self.requests.pop(form.get("request") or "", None)
        if not req or req["exp"] <= time.time():
            return self._out(400, self._page("This request expired", "<p>Go back to the page and connect again.</p>"))
        base = req["base"]
        if form.get("decision") != "allow":
            return 302, "", {"Location": self._with_query(req["redirect"], {"error": "access_denied",
                             "error_description": "you chose Cancel", "state": req["state"], "iss": base})}
        acct = self.account.current()
        if not acct.get("signed_in"):
            with self.lock:  # keep the request so the page can retry after signing in
                self.requests[form["request"]] = req
            return self._out(409, self._page("Codex is signed out", "<p>Sign in to Codex first, then go back and press Allow again.</p>"))
        code = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            self.codes = {k: v for k, v in self.codes.items() if v["exp"] > now}
            self.codes[code] = {**req, "account": acct["key"], "exp": now + CODE_TTL}
        return 302, "", {"Location": self._with_query(req["redirect"], {"code": code, "state": req["state"], "iss": base})}

    # -- tokens
    def token(self, form: dict) -> dict:
        grant = form.get("grant_type")
        if grant == "authorization_code":
            with self.lock:
                rec = self.codes.pop(form.get("code") or "", None)  # one try per code
            if not rec or rec["exp"] <= time.time():
                raise OAuthError("invalid_grant", "the code is unknown, used or expired; connect again")
            if form.get("client_id") != rec["client"]:
                raise OAuthError("invalid_grant", "the code was issued to another client")
            if form.get("redirect_uri", rec["redirect"]) != rec["redirect"]:
                raise OAuthError("invalid_grant", "redirect_uri does not match the authorization request")
            if form.get("resource") and form["resource"].rstrip("/") != rec["resource"]:
                raise OAuthError("invalid_target", f"resource must be {rec['resource']}")
            verifier = form.get("code_verifier") or ""
            expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            if not hmac.compare_digest(expect, rec["challenge"]):
                raise OAuthError("invalid_grant", "code_verifier does not match the code_challenge")
            return self.store.issue(rec["client"], rec["account"])
        if grant == "refresh_token":
            raw = form.get("refresh_token") or ""
            h = _hash(raw)
            with self.store.lock:
                rec = self.store.token(raw, "refresh")
                if not rec:
                    stale = self.store.data["used"].get(h)
                    if stale:
                        # regression (review): two tabs refreshing together sent the same token twice and the second
                        # ended the sign-in. One more use right after rotation is a race, not theft.
                        if not stale.get("graced") and time.time() - stale.get("rotated", 0) <= REUSE_GRACE:
                            stale["graced"] = True
                            if stale["account"] == self.account.current().get("key"):
                                return self.store.issue(stale["client"], stale["account"], family=stale["family"])
                        else:  # a rotated-away token came back later: assume it leaked and end the whole sign-in
                            self.store.revoke_family(stale["family"])
                    raise OAuthError("invalid_grant", "the refresh token is unknown, used or expired; connect again")
                if form.get("client_id") and form["client_id"] != rec["client"]:
                    raise OAuthError("invalid_grant", "the refresh token was issued to another client")
                acct = self.account.current()
                if rec["account"] != acct.get("key"):
                    # regression (review): a half-written auth.json read as "signed out" revoked good sign-ins.
                    # Only a different signed-in account ends the sign-in; otherwise refuse and keep it.
                    if acct.get("signed_in"):
                        self.store.revoke_family(rec["family"])
                        raise OAuthError("invalid_grant", "Codex is now signed in to another account; connect again")
                    raise OAuthError("invalid_grant", "Codex is signed out (or its login file is unreadable); "
                                     "sign in to Codex and connect again")
                del self.store.data["tokens"][h]
                self.store.data["used"][h] = {"family": rec["family"], "client": rec["client"], "account": rec["account"],
                                              "rotated": time.time(), "exp": time.time() + REFRESH_TTL}
                return self.store.issue(rec["client"], rec["account"], family=rec["family"])
        raise OAuthError("unsupported_grant_type", "use authorization_code or refresh_token")

    def revoke(self, form: dict) -> None:
        raw = form.get("token") or ""
        with self.store.lock:
            rec = self.store.data["tokens"].get(_hash(raw))
            if rec:
                self.store.revoke_family(rec["family"])

    def check(self, raw: str) -> str | None:
        """None when the access token is good, else why not (for WWW-Authenticate)."""
        rec = self.store.token(raw, "access")
        if not rec:
            return "the token is unknown or expired"
        if rec["account"] != self.account.current().get("key"):
            return "Codex is now signed in to another account (or signed out); connect again"
        return None

    # -- pages
    @staticmethod
    def _with_query(uri: str, params: dict) -> str:
        sep = "&" if urlsplit(uri).query else "?"
        return uri + sep + urlencode({k: v for k, v in params.items() if v is not None})

    def consent_csp(self, redirect_origin: str | None, nonce: str) -> str:
        targets = "'self'" + (f" {redirect_origin}" if redirect_origin else "")
        return (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; connect-src 'self'; "
                f"form-action {targets}; frame-ancestors 'none'; base-uri 'none'")

    def _consent(self, req_id: str, client: dict, site: str, base: str, paired: bool) -> str:
        acct = self.account.current()
        e = html.escape
        script_on = True
        if not paired:
            # regression (review): without this, any local process could press Allow with a forged Origin.
            account = ('<div class="acct warn"><b>This browser is not paired with plugin-grade yet.</b> '
                       'Open the pairing link that <code>pgrade serve</code> printed (it opens it for you with '
                       '<code>--open</code>), then connect again. Pairing proves this is your browser, not another '
                       'program on the computer; it is needed once per browser. Pairing is per address: open the page at 127.0.0.1, as the link does, not localhost.</div>')
            allow_attr = " disabled"
            script_on = False
        elif acct.get("signed_in"):
            who = e(acct.get("email") or acct.get("name") or "this computer's Codex login")
            plan = f" · {e(acct['plan'].capitalize())}" if acct.get("plan") else ""
            account = (f'<div class="acct"><span class="dot"></span>Signed in to Codex as <b>{who}</b>'
                       f'<span class="muted"> ({e(acct["mode"])}{plan})</span></div>')
            allow_attr = ""
        else:
            account = ('<div class="acct warn">Codex is not signed in on this computer.'
                       '<button type="button" id="login" class="secondary">Sign in with ChatGPT</button>'
                       '<div id="login-msg" class="muted"></div></div>')
            allow_attr = " disabled"
        roots = "".join(f"<li><code>{e(r)}</code></li>" for r in self.roots)
        body = f"""
<p class="lead"><b>{e(site)}</b> wants to use plugin-grade on this computer<span class="muted"> ({e(client['client_name'])})</span>.</p>
{account}
<p>If you allow it, that page can:</p>
<ul>
  <li>list your plugins and read and edit their <code>.plugin-grade/bench.toml</code>{' in:' if roots else ''}</li>
  {f'<ul class="roots">{roots}</ul>' if roots else ''}
  <li>start grading runs: Codex sessions on your login, which count against your Codex usage</li>
  <li>read the results of past runs</li>
</ul>
<p class="muted">Access lasts until you disconnect on that page, Codex signs out, or 30 days without use.</p>
<form method="post" action="/authorize">
  <input type="hidden" name="request" value="{e(req_id)}">
  <div class="row">
    <button name="decision" value="deny" class="secondary">Cancel</button>
    <button name="decision" value="allow" id="allow"{allow_attr}>Allow</button>
  </div>
</form>"""
        script = f"""
const b = document.getElementById('login');
if (b) b.onclick = async () => {{
  b.disabled = true;
  const m = document.getElementById('login-msg');
  try {{
    const r = await fetch('/oauth/codex-login', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: '{{}}'}});
    const j = await r.json();
    m.textContent = (j.message || j.error_description || '') + ' Finish there; this page continues by itself.';
    const t = setInterval(async () => {{
      const s = await fetch('/oauth/codex-status').then(r => r.json()).catch(() => null);
      if (s && s.signed_in) {{ clearInterval(t); location.reload(); }}
    }}, 1500);
  }} catch (err) {{ m.textContent = 'Could not start the sign-in: ' + err; b.disabled = false; }}
}};"""
        return self._page("Connect to plugin-grade", body, script if script_on else "")

    @staticmethod
    def _page(title: str, body: str, script: str = "") -> str:
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
:root{{color-scheme:light dark;--fg:#0a0a0a;--muted:#737373;--bg:#fafafa;--card:#fff;--border:#e5e5e5;--primary:#171717;--on:#fafafa}}
@media (prefers-color-scheme:dark){{:root{{--fg:#fafafa;--muted:#a3a3a3;--bg:#0a0a0a;--card:#171717;--border:#262626;--primary:#fafafa;--on:#171717}}}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--fg);font:14px/1.55 ui-sans-serif,system-ui,-apple-system,sans-serif}}
main{{width:min(520px,92vw);background:var(--card);border:1px solid var(--border);border-radius:14px;padding:28px 28px 22px;box-shadow:0 1px 2px rgba(0,0,0,.04)}}
h1{{font-size:18px;margin:0 0 14px}} .lead{{font-size:15px}} .muted{{color:var(--muted)}} ul{{padding-left:20px}} .roots{{margin:2px 0 6px}}
code{{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;background:color-mix(in srgb,var(--fg) 7%,transparent);padding:1px 5px;border-radius:5px}}
.acct{{border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin:14px 0}} .warn{{border-color:#f59e0b}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;background:#22c55e;margin-right:8px}}
.row{{display:flex;gap:10px;justify-content:flex-end;margin-top:18px}}
button{{font:inherit;font-weight:500;border-radius:8px;padding:8px 16px;border:1px solid var(--primary);background:var(--primary);color:var(--on);cursor:pointer}}
button.secondary{{background:transparent;color:var(--fg);border-color:var(--border)}} button:disabled{{opacity:.45;cursor:not-allowed}}
#login{{display:block;margin:10px 0 4px}}
</style></head><body><main><h1>{html.escape(title)}</h1>{body}</main>{'<script nonce="__NONCE__">' + script + '</script>' if script else ''}</body></html>"""
