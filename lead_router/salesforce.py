"""Push scored and routed leads to Salesforce as upserts by external ID (Event_Id__c).

Nothing here decides a score or an owner: it only copies what SQLite already holds.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

import requests

from .alerts import send_alert
from .config import ROOT

REQUIRED_ENV = ("SALESFORCE_INSTANCE_URL", "SALESFORCE_CLIENT_ID", "SALESFORCE_CLIENT_SECRET")

# Reps are fictional, so they are not Salesforce users. OwnerId stays with the Run As user,
# and the routing result is recorded in Routed_Team__c / Routed_Rep__c.
EXTERNAL_ID_FIELD = "Event_Id__c"
# Overridable with SALESFORCE_API_VERSION; `--check` confirms your org offers it.
DEFAULT_API_VERSION = "v66.0"
TIMEOUT_SECONDS = 30


def build_payload(lead, account):
    """Build the Salesforce Lead body for one lead row and its account row.

    No real person's name, email or phone is sent. LastName is a placeholder built from the
    event id (Salesforce requires one) and the external ID itself goes in the URL, not the body.
    """
    reasons = json.loads(lead["score_reasons"]) if lead["score_reasons"] else []
    return {
        "LastName": f"Requester {lead['event_id']}",
        "Company": account["company_name"],
        "Title": lead["requester_role"],
        "LeadSource": "Web",
        "NumberOfEmployees": account["employee_count"],
        "Website": lead["domain"],
        "Description": lead["message"],
        "Lead_Score__c": lead["score"],
        "Score_Reasons__c": "\n".join(reasons),
        "Lead_Band__c": lead["band"],
        "Routed_Team__c": lead["team"],
        "Routed_Rep__c": lead["owner"],
        "Routed_At__c": lead["routed_at"],
        "Needs_Review__c": account["needs_review"],
    }


def unsynced_leads(conn):
    """Leads not yet pushed, oldest request first. Returns [(lead_row, account_row), ...].

    salesforce_id IS NULL only saves calls. The external ID is what prevents duplicates.
    """
    leads = conn.execute(
        "SELECT * FROM leads WHERE salesforce_id IS NULL ORDER BY requested_at, id"
    ).fetchall()
    out = []
    for lead in leads:
        account = conn.execute("SELECT * FROM accounts WHERE domain = ?", (lead["domain"],)).fetchone()
        out.append((lead, account))
    return out


class SalesforceError(Exception):
    """A Salesforce call failed. The message never contains the payload, token or secret."""


class SalesforceClient:
    """Minimal Salesforce REST client using the OAuth client credentials flow.

    `session` is anything with .request(method, url, **kwargs); tests pass a fake, so they never reach Salesforce.
    """

    def __init__(self, instance_url, client_id, client_secret, api_version=DEFAULT_API_VERSION, session=None):
        parsed = urlparse(instance_url.strip())
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("SALESFORCE_INSTANCE_URL must be an https:// URL (your My Domain URL)")
        if parsed.hostname in ("login.salesforce.com", "test.salesforce.com"):
            raise ValueError("Use your My Domain URL (ends in .my.salesforce.com), not login.salesforce.com: "
                             "the client credentials flow only works against your own domain")
        self.base = f"https://{parsed.netloc}"
        self.client_id = client_id
        self._client_secret = client_secret
        self.api_version = api_version
        self.session = session or requests.Session()
        self._token = None

    # -- plumbing --
    def _request(self, method, url, **kwargs):
        try:
            return self.session.request(method, url, timeout=TIMEOUT_SECONDS, **kwargs)
        except requests.RequestException as exc:
            raise SalesforceError(f"network error: {type(exc).__name__}") from None

    @staticmethod
    def _error_text(response):
        """Short, safe description of an error response: Salesforce's own error codes and messages."""
        try:
            body = response.json()
        except ValueError:
            return f"HTTP {response.status_code}"
        if isinstance(body, list):
            parts = [f"{e.get('errorCode', 'ERROR')}: {e.get('message', '')}" for e in body if isinstance(e, dict)]
        elif isinstance(body, dict):
            parts = [f"{body.get('error', 'error')}: {body.get('error_description', '')}"]
        else:
            parts = []
        return f"HTTP {response.status_code} " + "; ".join(parts)[:300]

    def get_token(self, force=False):
        if self._token and not force:
            return self._token
        response = self._request(
            "POST", f"{self.base}/services/oauth2/token",
            data={"grant_type": "client_credentials"}, auth=(self.client_id, self._client_secret),
        )
        if response.status_code != 200:
            raise SalesforceError(f"token request failed: {self._error_text(response)}")
        token = response.json().get("access_token")
        if not token:
            raise SalesforceError("token request failed: no access_token in response")
        self._token = token
        return token

    def _api(self, method, path, **kwargs):
        """Call the REST API; if the token was rejected (401), fetch a new one and retry once."""
        url = f"{self.base}/services/data/{self.api_version}/{path}"
        for attempt in (1, 2):
            headers = {"Authorization": f"Bearer {self.get_token(force=attempt == 2)}"}
            response = self._request(method, url, headers=headers, **kwargs)
            if response.status_code != 401 or attempt == 2:
                return response

    # -- operations --
    def upsert_lead(self, event_id, payload):
        """PATCH by external ID. Returns ('created' | 'updated', salesforce_id)."""
        path = f"sobjects/Lead/{EXTERNAL_ID_FIELD}/{quote(event_id, safe='')}"
        response = self._api("PATCH", path, json=payload)
        if response.status_code == 201:
            return "created", response.json()["id"]
        if response.status_code in (200, 204):  # updated (a live org answered 200): look the id up
            lookup = self._api("GET", path, params={"fields": "Id"})
            if lookup.status_code != 200:
                raise SalesforceError(f"id lookup after update failed: {self._error_text(lookup)}")
            return "updated", lookup.json()["Id"]
        raise SalesforceError(f"upsert failed: {self._error_text(response)}")

    def check(self, expected_fields):
        """Verify token, API version and custom fields. Returns a list of (ok, message) lines. Never prints secrets."""
        results = []
        self.get_token(force=True)
        results.append((True, "token: OK (client credentials flow works)"))
        versions = self._request("GET", f"{self.base}/services/data/")
        offered = [v.get("version") for v in versions.json()] if versions.status_code == 200 else []
        wanted = self.api_version.lstrip("v")
        if wanted in offered:
            results.append((True, f"API version {self.api_version}: available"))
        else:
            latest = max(offered, key=float) if offered else "unknown"
            results.append((False, f"API version {self.api_version} not offered; set SALESFORCE_API_VERSION=v{latest}"))
        describe = self._api("GET", "sobjects/Lead/describe")
        if describe.status_code != 200:
            results.append((False, f"cannot read Lead fields: {self._error_text(describe)}"))
            return results
        fields = {f["name"]: f for f in describe.json().get("fields", [])}
        missing = sorted(set(expected_fields) - set(fields))
        if missing:
            results.append((False, "Lead fields missing or not visible to the Run As user: " + ", ".join(missing)))
        else:
            results.append((True, f"Lead fields: all {len(expected_fields)} custom fields visible"))
        ext = fields.get(EXTERNAL_ID_FIELD)
        if ext and not (ext.get("externalId") and ext.get("unique")):
            results.append((False, f"{EXTERNAL_ID_FIELD} must be marked both External ID and Unique"))
        return results


def custom_field_names():
    """Every custom Lead field this code writes, plus the external ID field."""
    sample = {k for k in build_payload(_SAMPLE_LEAD, _SAMPLE_ACCOUNT) if k.endswith("__c")}
    return sorted(sample | {EXTERNAL_ID_FIELD})


_SAMPLE_LEAD = {"event_id": "x", "requester_role": None, "domain": "x", "message": None, "score": 0,
                "score_reasons": None, "band": None, "team": None, "owner": None, "routed_at": None}
_SAMPLE_ACCOUNT = {"company_name": "x", "employee_count": None, "needs_review": None}


def load_env_file(path=None):
    """Read KEY=VALUE lines from .env into os.environ. Real environment variables win. Values are never printed."""
    path = path or ROOT / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("'\"")
        if value:
            os.environ.setdefault(key.strip(), value)


def credentials_from_env(env=None):
    """Returns the three Salesforce settings, or None if any is missing (which means: dry run)."""
    env = os.environ if env is None else env
    values = {name: (env.get(name) or "").strip() for name in REQUIRED_ENV}
    return values if all(values.values()) else None


def upsert_path(event_id):
    return f"sobjects/Lead/{EXTERNAL_ID_FIELD}/{event_id}"


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(conn, step, status, detail, clock=_utc_now):
    conn.execute(
        "INSERT INTO runs_log (ran_at, step, status, detail) VALUES (?, ?, ?, ?)",
        (clock(), step, status, detail),
    )


def fail_once(conn, step, detail, alert, clock=_utc_now):
    """Log a failure and alert, once. A repeat of the same failure is silent once its alert was delivered.

    If an earlier alert could not be delivered (alerted=0), it is tried again instead of adding a second row.
    """
    row = conn.execute(
        "SELECT id, alerted FROM runs_log WHERE step = ? AND status = 'failed' AND detail = ?", (step, detail)
    ).fetchone()
    if row and row["alerted"]:
        return False
    with conn:
        if row:
            row_id = row["id"]
        else:
            row_id = conn.execute(
                "INSERT INTO runs_log (ran_at, step, status, detail) VALUES (?, ?, 'failed', ?)",
                (clock(), step, detail),
            ).lastrowid
    if alert(f"Salesforce sync failed ({step}): {detail}"):
        with conn:
            conn.execute("UPDATE runs_log SET alerted = 1 WHERE id = ?", (row_id,))
    return True


def _safe_detail(exc):
    """SalesforceError messages are already safe. For anything else log only the type, never its text."""
    return str(exc) if isinstance(exc, SalesforceError) else f"unexpected error: {type(exc).__name__}"


def sync(conn, client=None, out=print, clock=_utc_now, alert=send_alert):
    """Push unsynced leads. With no client this is a dry run: print each payload, send nothing."""
    leads = unsynced_leads(conn)
    if client is None:
        for lead, account in leads:
            out(f"DRY RUN  PATCH {upsert_path(lead['event_id'])}")
            out(json.dumps(build_payload(lead, account), indent=2, ensure_ascii=False))
        with conn:
            _log(conn, "salesforce_sync", "ok", f"dry run: {len(leads)} payloads printed, nothing sent", clock)
        return {"mode": "dry_run", "payloads": len(leads), "created": 0, "updated": 0, "failed": 0}

    counts = {"mode": "live", "payloads": len(leads), "created": 0, "updated": 0, "failed": 0}
    try:
        if leads:
            client.get_token()
    except Exception as exc:  # every lead would fail the same way: one failure row, one alert
        fail_once(conn, "salesforce_sync", _safe_detail(exc), alert, clock)
        counts.update(failed=len(leads), aborted=True)
        return counts

    for lead, account in leads:
        try:
            outcome, sf_id = client.upsert_lead(lead["event_id"], build_payload(lead, account))
        except Exception as exc:  # one bad lead must not stop the others
            fail_once(conn, f"salesforce:{lead['event_id']}", _safe_detail(exc), alert, clock)
            counts["failed"] += 1
            out(f"FAILED   {lead['event_id']}")
            continue
        with conn:
            conn.execute("UPDATE leads SET salesforce_id = ? WHERE event_id = ?", (sf_id, lead["event_id"]))
        counts[outcome] += 1
        out(f"{outcome.upper():<8} {lead['event_id']} -> {sf_id}")
    with conn:
        _log(conn, "salesforce_sync", "ok",
             f"live: created={counts['created']} updated={counts['updated']} failed={counts['failed']}", clock)
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description="Push scored and routed leads to Salesforce (upsert by external ID).")
    parser.add_argument("--db", default=None)
    parser.add_argument("--dry-run", action="store_true", help="print payloads and send nothing, even if credentials are set")
    parser.add_argument("--check", action="store_true", help="test the credentials and the custom fields; changes nothing")
    args = parser.parse_args(argv)

    from .db import DEFAULT_DB, connect

    load_env_file()
    creds = credentials_from_env()
    if args.check:
        if creds is None:
            print("Credentials not set: fill SALESFORCE_INSTANCE_URL, SALESFORCE_CLIENT_ID and SALESFORCE_CLIENT_SECRET.",
                  file=sys.stderr)
            return 1
        return run_check(creds)
    conn = connect(args.db or DEFAULT_DB)
    if args.dry_run or creds is None:
        reason = "--dry-run given" if args.dry_run else "Salesforce credentials not set"
        print(f"Dry run ({reason}): nothing will be sent.", file=sys.stderr)
        result = sync(conn)
    else:
        result = sync(conn, make_client(creds))
    print(f"mode={result['mode']} payloads={result['payloads']} created={result['created']} "
          f"updated={result['updated']} failed={result['failed']}", file=sys.stderr)
    return 1 if result["failed"] else 0


def make_client(creds, session=None):
    return SalesforceClient(
        creds["SALESFORCE_INSTANCE_URL"], creds["SALESFORCE_CLIENT_ID"], creds["SALESFORCE_CLIENT_SECRET"],
        api_version=os.environ.get("SALESFORCE_API_VERSION") or DEFAULT_API_VERSION, session=session,
    )


def run_check(creds, session=None, out=print):
    """Prints OK/FAIL lines only. Never prints the key, secret or token. Returns an exit code."""
    try:
        results = make_client(creds, session).check(custom_field_names())
    except (SalesforceError, ValueError) as exc:
        out(f"FAIL  {exc}")
        return 1
    for ok, message in results:
        out(f"{'OK  ' if ok else 'FAIL'}  {message}")
    return 0 if all(ok for ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
