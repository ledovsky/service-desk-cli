"""Thin client for the Jira Service Management customer REST API (/rest/servicedeskapi)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("SDESK_CONFIG", "~/.config/sdesk/config.toml")).expanduser()


class ConfigError(Exception):
    """Site, email or token is missing."""


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message


@dataclass
class Config:
    site: str
    email: str
    token: str

    @property
    def base(self) -> str:
        site = self.site.rstrip("/")
        if not site.startswith("http"):
            site = "https://" + site
        return site


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Environment variables win over the config file.

    SDESK_SITE, SDESK_EMAIL, SDESK_TOKEN; the file may give `token`, `token_file`
    or `token_command` (run through the shell, stdout is the token).
    """
    data: dict = {}
    if path.exists():
        with path.open("rb") as f:
            data = tomllib.load(f)
    site = os.environ.get("SDESK_SITE") or data.get("site")
    email = os.environ.get("SDESK_EMAIL") or data.get("email")
    token = os.environ.get("SDESK_TOKEN") or data.get("token")
    if not token and data.get("token_file"):
        token = Path(data["token_file"]).expanduser().read_text().strip()
    if not token and data.get("token_command"):
        res = subprocess.run(data["token_command"], shell=True, capture_output=True, text=True)
        if res.returncode != 0:
            raise ConfigError(f"token_command failed with status {res.returncode}")
        token = res.stdout.strip()
    missing = [n for n, v in (("site", site), ("email", email), ("token", token)) if not v]
    if missing:
        raise ConfigError(
            f"missing {', '.join(missing)}: set SDESK_SITE/SDESK_EMAIL/SDESK_TOKEN or {path}"
        )
    return Config(site=site, email=email, token=token)


class Client:
    def __init__(self, config: Config, timeout: float = 30):
        self.config = config
        self.timeout = timeout
        cred = f"{config.email}:{config.token}".encode()
        self._auth = "Basic " + base64.b64encode(cred).decode()

    # --- transport -------------------------------------------------------

    def request(self, method: str, path: str, params: dict | None = None, body=None):
        url = f"{self.config.base}/rest/servicedeskapi{path}"
        if params:
            q = {k: v for k, v in params.items() if v is not None}
            if q:
                url += "?" + urllib.parse.urlencode(q, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", self._auth)
        req.add_header("Accept", "application/json")
        # Required by a few experimental endpoints (approvals); harmless elsewhere.
        req.add_header("X-ExperimentalApi", "opt-in")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, _error_message(e.read())) from None
        if not raw:
            return None
        return json.loads(raw)

    def get(self, path: str, **params):
        return self.request("GET", path, params)

    def paged(self, path: str, limit: int | None = None, page: int = 50, **params) -> list:
        """Follow start/limit pages until isLastPage or `limit` items."""
        out: list = []
        start = 0
        while True:
            size = page if limit is None else min(page, limit - len(out))
            if size <= 0:
                break
            res = self.get(path, start=start, limit=size, **params)
            values = res.get("values", [])
            out.extend(values)
            if res.get("isLastPage", True) or not values:
                break
            start += len(values)
        return out

    # --- endpoints -------------------------------------------------------

    def service_desks(self) -> list:
        return self.paged("/servicedesk")

    def request_types(self, desk_id: str, search: str | None = None) -> list:
        return self.paged(f"/servicedesk/{desk_id}/requesttype", searchQuery=search)

    def request_type_fields(self, desk_id: str, type_id: str) -> dict:
        return self.get(f"/servicedesk/{desk_id}/requesttype/{type_id}/field")

    def requests(
        self,
        ownership: str = "ALL_REQUESTS",
        status: str = "OPEN_REQUESTS",
        desk_id: str | None = None,
        type_id: str | None = None,
        search: str | None = None,
        limit: int | None = None,
    ) -> list:
        return self.paged(
            "/request",
            limit=limit,
            requestOwnership=ownership,
            requestStatus=status,
            serviceDeskId=desk_id,
            requestTypeId=type_id,
            searchTerm=search,
        )

    def request_detail(self, key: str) -> dict:
        return self.get(f"/request/{key}", expand="participant,requestType,serviceDesk,status,sla")

    def comments(self, key: str, public: bool | None = None, internal: bool | None = None) -> list:
        return self.paged(
            f"/request/{key}/comment",
            public=_bool(public),
            internal=_bool(internal),
        )

    def add_comment(self, key: str, body: str, public: bool = True) -> dict:
        return self.request("POST", f"/request/{key}/comment", body={"body": body, "public": public})

    def approvals(self, key: str) -> list:
        return self.paged(f"/request/{key}/approval")

    def decide_approval(self, key: str, approval_id: str, decision: str) -> dict:
        return self.request(
            "POST", f"/request/{key}/approval/{approval_id}", body={"decision": decision}
        )

    def transitions(self, key: str) -> list:
        return self.paged(f"/request/{key}/transition")

    def transition(self, key: str, transition_id: str, comment: str | None = None) -> None:
        body: dict = {"id": transition_id}
        if comment:
            body["additionalComment"] = {"body": comment}
        self.request("POST", f"/request/{key}/transition", body=body)

    def create_request(
        self, desk_id: str, type_id: str, fields: dict, answers: dict | None = None
    ) -> dict:
        body: dict = {"serviceDeskId": desk_id, "requestTypeId": type_id, "requestFieldValues": fields}
        if answers:
            body["form"] = {"answers": answers}
        return self.request("POST", "/request", body=body)

    # --- JSM forms (api.atlassian.com/jira/forms) ------------------------

    _cloud_id: str | None = None

    def cloud_id(self) -> str:
        if self._cloud_id is None:
            with urllib.request.urlopen(
                f"{self.config.base}/_edge/tenant_info", timeout=self.timeout
            ) as resp:
                self._cloud_id = json.loads(resp.read())["cloudId"]
        return self._cloud_id

    def request_type_form(self, desk_id: str, type_id: str) -> dict | None:
        """Form design attached to a request type, or None when it has no form."""
        url = (
            f"https://api.atlassian.com/jira/forms/cloud/{self.cloud_id()}"
            f"/servicedesk/{desk_id}/requesttype/{type_id}/form"
        )
        req = urllib.request.Request(url)
        req.add_header("Authorization", self._auth)
        req.add_header("Accept", "application/json")
        req.add_header("X-ExperimentalApi", "opt-in")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise ApiError(e.code, _error_message(e.read())) from None


def _bool(v: bool | None) -> str | None:
    return None if v is None else ("true" if v else "false")


def _error_message(raw: bytes) -> str:
    try:
        d = json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")[:300]
    if isinstance(d, dict):
        if d.get("errorMessage"):
            return d["errorMessage"]
        if isinstance(d.get("errors"), list):
            return "; ".join(e.get("detail") or e.get("title") or str(e) for e in d["errors"])
        if d.get("errorMessages") or d.get("errors"):
            parts = list(d.get("errorMessages") or [])
            parts += [f"{k}: {v}" for k, v in (d.get("errors") or {}).items()]
            return "; ".join(parts)
    return str(d)[:300]
