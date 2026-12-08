#!/usr/bin/env python3
"""
Fetch Kaufland Card receipts via the (unofficial) Kaufland app API and render
them as app-style PDFs. All-in-one replacement for the kaufland-api project.

Auth: refresh token stored in ./auth.json. If missing or rejected, an automatic
browser login runs, filling the credentials from 1Password:

    op read op://Family/Kaufland/email
    op read op://Family/Kaufland/password

(`op` picks up OP_SERVICE_ACCOUNT_TOKEN automatically, so a 1Password service
account works without code changes.)

Usage:
    python3 fetch_receipts.py [--output receipts] [--period last-month] [--since 2026-01-01]

Outputs per receipt under <output>/YYYY-MM/YYYY-MM-DD/:
    <id>.json   raw transaction (authoritative record, keep this)
    <id>.pdf    app-style render (via render_app_pdf.py)
"""

import argparse
import base64
import hashlib
import json
import os
import re
import string
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import choice, token_urlsafe
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

CIDAAS_BASE = "https://account.kaufland.com"
API_BASE = "https://p.crm-dynamics.schwarz"
CLIENT_ID = "fb1b425b-ab2f-4140-aef9-20263b6cfa49"
LOYALTY_CLIENT_ID = "88207bfc-780b-400d-92ee-893ae72dab40"
REDIRECT_URI = "com.kaufland.kaufland://oauth/callback"
OAUTH_VERSION = "1.5.22"
APP_VERSION = "6.17.1"
PAGE_SIZE = 50

OP_EMAIL_REF = os.environ.get("KAUFLAND_OP_EMAIL", "op://Family/Kaufland/email")
OP_PASSWORD_REF = os.environ.get("KAUFLAND_OP_PASSWORD", "op://Family/Kaufland/password")

AUTH_FILE = Path(__file__).parent / "auth.json"


def op_read(ref: str) -> str:
    return subprocess.run(["op", "read", ref], capture_output=True, text=True, check=True).stdout.strip()


class KauflandApi:
    def __init__(self, country="DE", language="de", refresh_token="", user_id=""):
        self._country = country.upper()
        self._language = language.lower()
        self._refresh_token = refresh_token
        self._user_id = user_id
        self._token = ""
        self._expires = None
        self._code_verifier = ""
        self._oauth_state = ""
        self._basech = string.ascii_letters + string.digits + "-._~"

    def _pkce(self):
        verifier = "".join(choice(self._basech) for _ in range(64))
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _authorize_url(self):
        self._code_verifier, challenge = self._pkce()
        self._oauth_state = token_urlsafe(32)
        params = {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "ui_locales": f"{self._language}-{self._country}",
            "v": OAUTH_VERSION,
            "view_type": "login",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": self._oauth_state,
        }
        return f"{CIDAAS_BASE}/authz-srv/authz?{urlencode(params)}"

    def _exchange(self, payload):
        r = requests.post(f"{CIDAAS_BASE}/token-srv/token",
                          headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
                          data=payload, timeout=30)
        r.raise_for_status()
        body = r.json()
        self._expires = datetime.now(timezone.utc) + timedelta(seconds=body["expires_in"])
        self._token = body["access_token"]
        if body.get("refresh_token"):
            self._refresh_token = body["refresh_token"]
        return body

    def _renew_token(self):
        return self._exchange({"grant_type": "refresh_token", "refresh_token": self._refresh_token,
                               "client_id": CLIENT_ID, "v": OAUTH_VERSION})

    def _callback_code(self, url):
        parsed = urlparse(url)
        if parsed.scheme != "com.kaufland.kaufland" or parsed.netloc != "oauth":
            return None
        values = parse_qs(parsed.query)
        if values.get("state") != [self._oauth_state]:
            return None
        return values.get("code", [None])[0]

    def login_auto(self, timeout=300):
        """Browser login with credentials from 1Password; captures the OAuth code."""
        from playwright.sync_api import sync_playwright

        email, password = op_read(OP_EMAIL_REF), op_read(OP_PASSWORD_REF)
        codes = []

        def launch(p):
            # headed (visible) browser — Kaufland's WAF blocks headless automation.
            # Fall back to any cached Chromium if the pinned one is missing.
            import glob
            exes = [None] + sorted(glob.glob(str(Path.home() / "Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing")), reverse=True)
            last = None
            for exe in exes:
                try:
                    return p.chromium.launch(headless=False, executable_path=exe) if exe else p.chromium.launch(headless=False)
                except Exception as e:
                    last = e
            raise last

        with sync_playwright() as p:
            browser = launch(p)
            try:
                page = browser.new_page()
                page.route("com.kaufland.kaufland://**",
                           lambda route: (codes.append(self._callback_code(route.request.url)), route.abort())[1])
                page.on("response", lambda r: codes.append(self._callback_code(r.headers.get("location", "")))
                        if self._callback_code(r.headers.get("location", "")) else None)
                page.goto(self._authorize_url())
                # fill the cidaas login form (trusted input events)
                try:
                    page.wait_for_selector('input[name=username]', timeout=30000)
                    page.fill('input[name=username]', email)
                    page.fill('input[name=password]', password)
                    page.click('button[type=submit]')
                except Exception:
                    # WAF may block pure automation; the headed window is open —
                    # complete the login manually there. Credentials come from 1Password.
                    print(f"Auto-fill failed (page: {page.title()!r}). Complete the login in the opened browser window manually.", flush=True)
                deadline = time.monotonic() + timeout
                while not any(codes):
                    if page.is_closed() or time.monotonic() >= deadline:
                        raise RuntimeError("Login timed out or was closed. Run again.")
                    page.wait_for_timeout(250)
                code = next(c for c in codes if c)
                body = self._exchange({
                    "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID,
                    "redirect_uri": REDIRECT_URI, "code_verifier": self._code_verifier, "v": OAUTH_VERSION,
                })
                info = requests.get(f"{CIDAAS_BASE}/users-srv/userinfo",
                                    headers={"Accept": "application/json", "Authorization": f"Bearer {self._token}"},
                                    timeout=30)
                info.raise_for_status()
                self._user_id = info.json()["sub"]
                return body
            finally:
                if browser.is_connected():
                    browser.close()

    def _headers(self):
        if not self._token or self._expires is None or datetime.now(timezone.utc) >= self._expires:
            if not self._refresh_token:
                raise RuntimeError("No auth. Run login first.")
            self._renew_token()
        if not self._user_id:
            raise RuntimeError("No user id. Run login first.")
        return {"Accept": "application/json", "Authorization": f"Bearer {self._token}",
                "client-id": LOYALTY_CLIENT_ID, "app-platform": "Android", "app-version": APP_VERSION}

    def iter_receipts(self, since=None, until=None):
        start = 0
        seen = set()
        while True:
            url = (f"{API_BASE}/api/v2/customers/{quote(self._user_id, safe='')}/transactions"
                   f"?{urlencode({'start': start, 'limit': PAGE_SIZE, 'country': self._country, 'version': 2})}")
            r = requests.get(url, headers=self._headers(), timeout=30)
            if r.status_code == 401:
                self._renew_token()
                r = requests.get(url, headers=self._headers(), timeout=30)
            r.raise_for_status()
            payload = r.json()
            tickets = payload if isinstance(payload, list) else payload.get("transactions", [])
            if not tickets:
                return
            for t in tickets:
                tid = str(t["id"]).strip()
                if tid in seen:
                    continue
                seen.add(tid)
                yield t
            if len(tickets) < PAGE_SIZE:
                return
            start += len(tickets)


def load_or_login() -> KauflandApi:
    api = KauflandApi()
    if AUTH_FILE.exists():
        auth = json.loads(AUTH_FILE.read_text())
        api._refresh_token = auth.get("refresh_token", "")
        api._user_id = auth.get("user_id", "")
    try:
        if not api._refresh_token:
            raise RuntimeError("no token")
        requests.get(f"{API_BASE}/api/v2/customers/{quote(api._user_id, safe='')}/transactions?start=0&limit=1&country=DE&version=2",
                     headers=api._headers(), timeout=30).raise_for_status()
        print("Using saved auth.")
        return api
    except Exception:
        print("Saved auth missing/invalid — running automatic login via 1Password…")
        api = KauflandApi()
        api.login_auto()
        AUTH_FILE.write_text(json.dumps({"refresh_token": api._refresh_token, "user_id": api._user_id}))
        AUTH_FILE.chmod(0o600)
        print(f"Login saved to {AUTH_FILE} (keep private).")
        return api


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", default="receipts")
    ap.add_argument("--since", default=None)
    args = ap.parse_args()

    from render_app_pdf import render

    api = load_or_login()
    out = Path(args.output)
    count = 0
    for t in api.iter_receipts():
        ts = t.get("timestamp", "")
        day = ts[:10] if ts else "unknown"
        month = day[:7] if day != "unknown" else "unknown"
        d = out / month / day
        d.mkdir(parents=True, exist_ok=True)
        jf = d / f"{day}_{t['id']}.json"
        jf.write_text(json.dumps(t, ensure_ascii=False, indent=1))
        try:
            render(str(jf), str(d / f"{day}_{t['id']}_app.pdf"))
        except Exception as e:
            print(f"render failed for {t['id']}: {e}", file=sys.stderr)
        count += 1
    print(f"Fetched {count} receipts into {out}/")


if __name__ == "__main__":
    main()
