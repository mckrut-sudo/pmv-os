"""Minimal ERPNext / Frappe client for old versions (tested target: v7.2).

v7 has no API keys, so the program logs in with the bot user's e-mail and
password and keeps the session cookie, exactly like a browser.
"""

from __future__ import annotations

import json
import re

import requests


class ERPNextError(RuntimeError):
    pass


class LoginError(ERPNextError):
    """Wrong email or password."""


class ERPNext:
    def __init__(self, url: str, timeout: int = 30):
        self.url = url.rstrip("/")
        self.s = requests.Session()
        self.timeout = timeout

    # ------------------------------------------------------------------ session
    def login(self, user: str, password: str) -> None:
        r = self.s.post(f"{self.url}/api/method/login",
                        data={"usr": user, "pwd": password}, timeout=self.timeout)
        if r.status_code != 200:
            raise LoginError("ล็อกอิน ERPNext ไม่สำเร็จ ตรวจอีเมลและรหัสผ่านของบัญชีบอท")
        # Writes may need the CSRF token that /desk embeds in the page.
        try:
            page = self.s.get(f"{self.url}/desk", timeout=self.timeout).text
            m = re.search(r"csrf_token\s*[=:]\s*[\"']([^\"']+)[\"']", page)
            if m and m[1] not in ("None", "{{ csrf_token }}"):
                self.s.headers["X-Frappe-CSRF-Token"] = m[1]
        except requests.RequestException:
            pass

    def logout(self) -> None:
        try:
            self.s.get(f"{self.url}/api/method/logout", timeout=self.timeout)
        except requests.RequestException:
            pass

    # ------------------------------------------------------------------ helpers
    def _check(self, r: requests.Response) -> dict:
        if r.status_code == 403:
            raise ERPNextError("บัญชีบอทไม่มีสิทธิ์ทำรายการนี้ ตรวจ Role Permissions ของ Car Insurance")
        if r.status_code >= 400:
            msg = r.text[:300]
            try:
                body = r.json()
                msg = body.get("exception") or body.get("_server_messages") or msg
            except ValueError:
                pass
            raise ERPNextError(f"ERPNext ตอบกลับ {r.status_code}: {msg}")
        return r.json()

    # ------------------------------------------------------------------ meta
    def get_meta(self, doctype: str) -> dict:
        """Field list of a DocType (works for any user who can read it)."""
        r = self.s.get(f"{self.url}/api/method/frappe.desk.form.load.getdoctype",
                       params={"doctype": doctype}, timeout=self.timeout)
        docs = self._check(r).get("docs") or []
        for d in docs:
            if d.get("name") == doctype:
                return d
        raise ERPNextError(f"ไม่พบ DocType {doctype}")

    # ------------------------------------------------------------------ data
    def find(self, doctype: str, filters: list, fields: list[str], limit: int = 20) -> list[dict]:
        r = self.s.get(f"{self.url}/api/resource/{doctype}", params={
            "filters": json.dumps(filters),
            "fields": json.dumps(fields),
            "limit_page_length": limit,
        }, timeout=self.timeout)
        return self._check(r).get("data", [])

    def update(self, doctype: str, name: str, values: dict) -> dict:
        r = self.s.put(f"{self.url}/api/resource/{doctype}/{name}",
                       data={"data": json.dumps(values)}, timeout=self.timeout)
        return self._check(r).get("data", {})
