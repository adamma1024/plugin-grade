"""OAuth 2.1 sign-in for the local MCP server (MCP authorization spec): discovery, client registration,
consent bound to the user's Codex login, PKCE code exchange, refresh rotation, revocation."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from plugin_grade import mcp_server  # noqa: E402

HOSTED = "https://grade.example.app"


def b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def write_codex_login(home: Path, email="ada@example.com", account="acct-1", user="user-1"):
    claims = {"email": email, "name": "Ada", "sub": user,
              "https://api.openai.com/auth": {"chatgpt_account_id": account, "chatgpt_plan_type": "pro"}}
    tokens = {"id_token": f"{b64({'alg': 'none'})}.{b64(claims)}.sig", "access_token": "AT-" + "x" * 30,
              "refresh_token": "RT-" + "y" * 30, "account_id": account}
    home.mkdir(parents=True, exist_ok=True)
    (home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens}))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


class OAuthBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.codex_home = root / "codex"
        self.state = root / "state"
        write_codex_login(self.codex_home)
        env = {"PGRADE_USER_CODEX_HOME": str(self.codex_home), "PGRADE_STATE_DIR": str(self.state)}
        self._old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(self._restore)
        (root / "plugins").mkdir()
        self.start()

    def _restore(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def start(self, token=None):
        self.http = mcp_server.HttpServer(mcp_server.Server(roots=[Path(self.tmp.name) / "plugins"]), port=0,
                                          token=token, origins=[HOSTED])
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.http.port}"
        self.addCleanup(self.http.shutdown)

    def restart(self, token=None):
        self.http.shutdown()
        self.start(token)

    # -- http helpers
    def req(self, path, data=None, method=None, headers=None, form=False):
        body = None
        hdrs = dict(headers or {})
        if data is not None:
            if form:
                body = urllib.parse.urlencode(data).encode()
                hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
            else:
                body = json.dumps(data).encode()
                hdrs.setdefault("Content-Type", "application/json")
        r = urllib.request.Request(self.base + path, data=body, method=method, headers=hdrs)
        try:
            with OPENER.open(r, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def jreq(self, *a, **k):
        code, h, body = self.req(*a, **k)
        return code, h, (json.loads(body) if body else None)

    def mcp(self, token, origin=HOSTED):
        hdrs = {"Accept": "application/json, text/event-stream", "Origin": origin}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        return self.jreq("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=hdrs)

    # -- flow helpers
    def register(self, redirect=HOSTED + "/oauth/callback"):
        return self.jreq("/register", {"client_name": "Plugin Grade web", "redirect_uris": [redirect],
                                       "grant_types": ["authorization_code", "refresh_token"],
                                       "response_types": ["code"], "token_endpoint_auth_method": "none"},
                         headers={"Origin": HOSTED})

    def consent(self, client_id, redirect=HOSTED + "/oauth/callback", verifier=None, state="st-1", extra=None):
        verifier = verifier or secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "code_challenge": challenge,
             "code_challenge_method": "S256", "state": state, "resource": self.base + "/mcp", **(extra or {})}
        code, headers, body = self.req("/authorize?" + urllib.parse.urlencode(q))
        return code, headers, body.decode(), verifier

    def decide(self, html, allow=True, origin=None):
        m = re.search(r'name="request" value="([^"]+)"', html)
        self.assertTrue(m, html[:400])
        return self.req("/authorize", {"request": m.group(1), "decision": "allow" if allow else "deny"}, form=True,
                        headers={"Origin": origin or self.base})

    def sign_in(self):
        _, _, client = self.register()
        _, _, html, verifier = self.consent(client["client_id"])
        code, headers, _ = self.decide(html)
        self.assertEqual(code, 302)
        loc = urllib.parse.urlsplit(headers["Location"])
        q = dict(urllib.parse.parse_qsl(loc.query))
        self.assertEqual(q["state"], "st-1")
        code, _, tok = self.jreq("/token", {"grant_type": "authorization_code", "code": q["code"],
                                             "client_id": client["client_id"], "code_verifier": verifier,
                                             "redirect_uri": HOSTED + "/oauth/callback",
                                             "resource": self.base + "/mcp"},
                                 form=True, headers={"Origin": HOSTED})
        self.assertEqual(code, 200, tok)
        return client, tok


class DiscoveryTests(OAuthBase):
    def test_unauthenticated_mcp_points_to_resource_metadata(self):
        code, h, _ = self.mcp(None)
        self.assertEqual(code, 401)
        self.assertIn(f'resource_metadata="{self.base}/.well-known/oauth-protected-resource/mcp"', h["WWW-Authenticate"])
        self.assertIn("WWW-Authenticate", h["Access-Control-Expose-Headers"])  # the browser SDK must read it

    def test_metadata_documents(self):
        for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
            code, h, prm = self.jreq(path, headers={"Origin": HOSTED})
            self.assertEqual(code, 200)
            self.assertEqual(prm["resource"], self.base + "/mcp")
            self.assertEqual(prm["authorization_servers"], [self.base])
            self.assertEqual(h["Access-Control-Allow-Origin"], HOSTED)
        code, _, asm = self.jreq("/.well-known/oauth-authorization-server", headers={"Origin": HOSTED})
        self.assertEqual(asm["issuer"], self.base)
        self.assertEqual(asm["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(asm["token_endpoint_auth_methods_supported"], ["none"])
        for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint"):
            self.assertTrue(asm[k].startswith(self.base + "/"), k)

    def test_metadata_follows_the_host_the_client_used(self):
        code, _, prm = self.jreq("/.well-known/oauth-protected-resource/mcp",
                                 headers={"Host": f"localhost:{self.http.port}"})
        self.assertEqual(prm["resource"], f"http://localhost:{self.http.port}/mcp")

    def test_foreign_origin_gets_no_metadata(self):
        code, _, _ = self.jreq("/.well-known/oauth-authorization-server", headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)


class RegistrationTests(OAuthBase):
    def test_redirects_must_be_on_allowed_origins(self):
        for bad in ("https://evil.example/cb", "javascript:alert(1)", HOSTED + "/cb#frag", "ftp://127.0.0.1/cb"):
            code, _, body = self.register(bad)
            self.assertEqual(code, 400, bad)
            self.assertEqual(body["error"], "invalid_redirect_uri")
        for good in (HOSTED + "/oauth/callback", "http://127.0.0.1:61234/callback", "http://localhost:5173/oauth/callback"):
            code, _, body = self.register(good)
            self.assertEqual(code, 201, good)
            self.assertEqual(body["redirect_uris"], [good])
            self.assertTrue(body["client_id"])


class ConsentTests(OAuthBase):
    def test_consent_names_the_site_and_the_codex_account(self):
        _, _, client = self.register()
        code, h, html, _ = self.consent(client["client_id"])
        self.assertEqual(code, 200)
        self.assertIn("grade.example.app", html)
        self.assertIn("ada@example.com", html)
        self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Frame-Options"], "DENY")
        # regression: with no-referrer, browsers send `Origin: null` on the Allow form post and the server refused it.
        self.assertEqual(h["Referrer-Policy"], "same-origin")

    def test_bad_requests_never_redirect(self):
        _, _, client = self.register()
        code, h, html, _ = self.consent(client["client_id"], redirect="https://evil.example/cb")
        self.assertEqual(code, 400)
        self.assertNotIn("Location", h)
        code, _, _, _ = self.consent("no-such-client")
        self.assertEqual(code, 400)

    def test_plain_pkce_is_refused(self):
        _, _, client = self.register()
        code, h, _, _ = self.consent(client["client_id"], extra={"code_challenge_method": "plain"})
        self.assertEqual(code, 302)
        self.assertIn("error=invalid_request", h["Location"])

    def test_decision_must_come_from_the_consent_page(self):
        _, _, client = self.register()
        _, _, html, _ = self.consent(client["client_id"])
        code, _, _ = self.decide(html, origin=HOSTED)  # a site cannot click Allow for the user
        self.assertEqual(code, 403)
        code, _, _ = self.req("/authorize", {"request": "forged", "decision": "allow"}, form=True,
                              headers={"Origin": self.base})
        self.assertEqual(code, 400)

    def test_deny_returns_access_denied(self):
        _, _, client = self.register()
        _, _, html, _ = self.consent(client["client_id"])
        code, h, _ = self.decide(html, allow=False)
        self.assertEqual(code, 302)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(h["Location"]).query))
        self.assertEqual((q["error"], q["state"]), ("access_denied", "st-1"))

    def test_signed_out_codex_cannot_be_allowed(self):
        (self.codex_home / "auth.json").unlink()
        _, _, client = self.register()
        code, _, html, _ = self.consent(client["client_id"])
        self.assertEqual(code, 200)
        self.assertIn("Sign in with ChatGPT", html)
        code, _, _ = self.decide(html)
        self.assertEqual(code, 409)


class TokenTests(OAuthBase):
    def test_full_flow_then_mcp_works(self):
        _, tok = self.sign_in()
        self.assertEqual(tok["token_type"], "Bearer")
        self.assertGreater(tok["expires_in"], 0)
        self.assertTrue(tok["refresh_token"])
        code, _, body = self.mcp(tok["access_token"])
        self.assertEqual(code, 200)
        self.assertIn("tools", body["result"])

    def test_tokens_are_stored_hashed_and_private(self):
        _, tok = self.sign_in()
        f = self.state / "oauth.json"
        self.assertTrue(f.is_file())
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        text = f.read_text()
        self.assertNotIn(tok["access_token"], text)
        self.assertNotIn(tok["refresh_token"], text)

    def test_tokens_survive_a_server_restart(self):
        _, tok = self.sign_in()
        self.restart()
        self.assertEqual(self.mcp(tok["access_token"])[0], 200)

    def test_wrong_verifier_and_code_reuse_fail(self):
        _, _, client = self.register()
        _, _, html, verifier = self.consent(client["client_id"])
        _, h, _ = self.decide(html)
        code_ = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(h["Location"]).query))["code"]
        form = {"grant_type": "authorization_code", "code": code_, "client_id": client["client_id"],
                "redirect_uri": HOSTED + "/oauth/callback"}
        code, _, body = self.jreq("/token", {**form, "code_verifier": "wrong" * 10}, form=True)
        self.assertEqual((code, body["error"]), (400, "invalid_grant"))
        code, _, body = self.jreq("/token", {**form, "code_verifier": verifier}, form=True)
        self.assertEqual((code, body["error"]), (400, "invalid_grant"))  # a failed try burns the code

    def test_refresh_rotates_and_reuse_revokes_the_family(self):
        client, tok = self.sign_in()
        form = {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": client["client_id"]}
        code, _, new = self.jreq("/token", form, form=True)
        self.assertEqual(code, 200, new)
        self.assertNotEqual(new["refresh_token"], tok["refresh_token"])
        self.assertEqual(self.mcp(new["access_token"])[0], 200)
        code, _, body = self.jreq("/token", form, form=True)  # the old refresh token again: stolen copy
        self.assertEqual((code, body["error"]), (400, "invalid_grant"))
        self.assertEqual(self.mcp(new["access_token"])[0], 401)

    def test_codex_account_change_invalidates_tokens(self):
        _, tok = self.sign_in()
        write_codex_login(self.codex_home, email="bob@example.com", account="acct-2", user="user-2")
        code, h, _ = self.mcp(tok["access_token"])
        self.assertEqual(code, 401)
        self.assertIn('error="invalid_token"', h["WWW-Authenticate"])

    def test_revoke(self):
        client, tok = self.sign_in()
        code, _, _ = self.req("/revoke", {"token": tok["refresh_token"], "client_id": client["client_id"]}, form=True,
                              headers={"Origin": HOSTED})
        self.assertEqual(code, 200)
        self.assertEqual(self.mcp(tok["access_token"])[0], 401)

    def test_static_token_only_when_given(self):
        self.assertEqual(self.mcp("t0ken")[0], 401)
        self.restart(token="t0ken")
        self.assertEqual(self.mcp("t0ken")[0], 200)


if __name__ == "__main__":
    unittest.main()
