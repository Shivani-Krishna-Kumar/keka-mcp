"""Keka MCP server: read projects, tasks and time entries, and add timesheet entries.

Runs over stdio. Configuration comes only from environment variables (see README):
KEKA_COMPANY, KEKA_CLIENT_ID, KEKA_CLIENT_SECRET, KEKA_API_KEY, and optionally
KEKA_ENV (keka | kekademo, default keka) and KEKA_EMPLOYEE_ID.

Keka API: https://developers.keka.com. Limit: 50 requests per minute.
"""

import calendar
import json
import os
import re
import time
from datetime import date as Date, datetime
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

MAX_MINUTES_PER_ENTRY = 24 * 60
_ID = re.compile(r"^[0-9a-fA-F-]{8,64}$")  # Keka ids are GUIDs; keeps odd text out of URL paths


class KekaError(Exception):
    pass


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise KekaError(f"{name} is not set. See the README, section Configuration.")
    return value


def _check_id(label: str, value: str) -> str:
    if not _ID.match(value or ""):
        raise KekaError(f"{label} must be a Keka id (a GUID), got {value!r}.")
    return value


class KekaClient:
    """Keka REST client. Fetches an access token on first use and reuses it until it expires."""

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(timeout=30, transport=transport)
        self._token: str | None = None
        self._token_expires = 0.0

    def _env(self) -> str:
        env = os.environ.get("KEKA_ENV", "keka").strip() or "keka"
        if env not in ("keka", "kekademo"):
            raise KekaError("KEKA_ENV must be 'keka' (live) or 'kekademo' (sandbox).")
        return env

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        env = self._env()
        r = self._http.post(
            f"https://login.{env}.com/connect/token",
            data={
                "grant_type": "kekaapi",
                "scope": "kekaapi",
                "client_id": _required("KEKA_CLIENT_ID"),
                "client_secret": _required("KEKA_CLIENT_SECRET"),
                "api_key": _required("KEKA_API_KEY"),
            },
        )
        if r.status_code != 200:
            hint = (
                f" invalid_client: the client ID, client secret and API key do not match the "
                f"'{env}' environment (login.{env}.com). Live and sandbox credentials are separate, "
                "and all three must come from the same Keka API key."
                if "invalid_client" in r.text else ""
            )
            raise KekaError(f"Keka token request failed: HTTP {r.status_code} {r.text[:200]}.{hint}")
        body = r.json()
        self._token = body["access_token"]
        self._token_expires = time.time() + int(body.get("expires_in", 3600))
        return self._token

    def request(self, method: str, path: str, *, params: dict | None = None, json_body=None):
        url = f"https://{_required('KEKA_COMPANY')}.{self._env()}.com/api/v1{path}"
        r = self._http.request(
            method,
            url,
            params={k: v for k, v in (params or {}).items() if v is not None},
            json=json_body,
            headers={"Authorization": f"Bearer {self._access_token()}"},
        )
        if r.status_code >= 400:
            raise KekaError(f"Keka {method} {path} failed: HTTP {r.status_code} {r.text[:300]}")
        return r.json()


client = KekaClient()
mcp = FastMCP("keka")


def _employee_id(explicit: str | None) -> str:
    return _check_id("employee_id", explicit or _required("KEKA_EMPLOYEE_ID"))


def _dump(data) -> str:
    return json.dumps(data, indent=1, default=str)


@mcp.tool()
def keka_find_employee(search: str) -> str:
    """Find an employee by name, email or number. Use it once to get your KEKA_EMPLOYEE_ID."""
    return _dump(client.request("GET", "/hris/employees", params={"searchKey": search, "pageSize": 10}))


@mcp.tool()
def keka_list_projects(page: int = 1) -> str:
    """List PSA projects (id, name, status)."""
    return _dump(client.request("GET", "/psa/projects", params={"pageNumber": page, "pageSize": 50}))


@mcp.tool()
def keka_list_tasks(project_id: str) -> str:
    """List the tasks of one project. Use it to find the task_id for keka_add_time_entry."""
    return _dump(client.request("GET", f"/psa/projects/{_check_id('project_id', project_id)}/tasks"))


@mcp.tool()
def keka_add_task(
    project_id: str, name: str, description: str = "", start_date: str | None = None, confirm: bool = False
) -> str:
    """Add a task to a project. start_date is YYYY-MM-DD (default today).

    Without confirm=True nothing is sent: the task is only shown back.
    """
    if not name.strip():
        raise KekaError("name must not be empty.")
    path = f"/psa/projects/{_check_id('project_id', project_id)}/tasks"
    start = Date.fromisoformat(start_date) if start_date else Date.today()
    task = {"projectId": project_id, "name": name.strip(), "description": description,
            "startDate": f"{start.isoformat()}T00:00:00Z"}
    if not confirm:
        return _dump({"sent": False, "message": "Preview only. Call again with confirm=True to add it.",
                      "projectId": project_id, "task": task})
    return _dump({"sent": True, "response": client.request("POST", path, json_body=task)})


@mcp.tool()
def keka_list_time_entries(from_date: str | None = None, to_date: str | None = None, page: int = 1) -> str:
    """List my time entries between two dates (YYYY-MM-DD). Keka returns the last 30 days if both are empty."""
    params = {
        "from": from_date and Date.fromisoformat(from_date).isoformat(),
        "to": to_date and Date.fromisoformat(to_date).isoformat(),
        "employeeIds": _employee_id(None),
        "pageNumber": page,
        "pageSize": 50,
    }
    return _dump(client.request("GET", "/psa/timeentries", params=params))


@mcp.tool()
def keka_add_time_entry(
    project_id: str,
    task_id: str,
    minutes: int,
    day: str,
    comment: str = "",
    confirm: bool = False,
    auto_submit: bool = False,
    start_time: str | None = None,
) -> str:
    """Add one time entry to my timesheet.

    day is YYYY-MM-DD. Without confirm=True nothing is sent: the entry is only
    shown back so it can be checked. auto_submit=True also submits the timesheet
    for approval (Keka's own default); leave it False to submit by hand.
    start_time is HH:MM; the end is start_time + minutes. Some projects need it.
    """
    if not 1 <= minutes <= MAX_MINUTES_PER_ENTRY:
        raise KekaError(f"minutes must be between 1 and {MAX_MINUTES_PER_ENTRY}, got {minutes}.")
    day_iso = Date.fromisoformat(day).isoformat()
    entry = {
        "projectId": _check_id("project_id", project_id),
        "taskId": _check_id("task_id", task_id),
        "numberOfMinutes": minutes,
        "date": f"{day_iso}T00:00:00Z",
        "comment": comment,
    }
    if start_time:
        t = datetime.strptime(start_time, "%H:%M")
        start = t.hour * 60 + t.minute
        if start + minutes > 24 * 60:
            raise KekaError(f"start_time {start_time} + {minutes} minutes runs past midnight.")
        # Keka wants epoch milliseconds of the wall-clock time read as UTC (checked live: 08:25 is stored as 08:25).
        midnight_ms = calendar.timegm(Date.fromisoformat(day_iso).timetuple()) * 1000
        entry["startTime"] = midnight_ms + start * 60_000
        entry["endTime"] = midnight_ms + (start + minutes) * 60_000
    employee_id = _employee_id(None)
    if not confirm:
        return _dump({"sent": False, "message": "Preview only. Call again with confirm=True to add it.",
                      "employeeId": employee_id, "autoSubmit": auto_submit, "entry": entry})
    result = client.request(
        "POST",
        f"/psa/employees/{employee_id}/timeentries",
        params={"autoSubmit": str(auto_submit).lower()},
        json_body=[entry],
    )
    return _dump({"sent": True, "autoSubmit": auto_submit, "response": result})


TIMER_FILE = Path(__file__).with_name(".keka_timer.json")  # keka has no live timer: the start is kept here


def _timer() -> dict | None:
    return json.loads(TIMER_FILE.read_text()) if TIMER_FILE.exists() else None


@mcp.tool()
def keka_start_work(label: str) -> str:
    """Start tracking time on the work I am starting now. Keka has no live timer, so the
    start time is saved locally until keka_finish_work turns it into a task and time entry."""
    if t := _timer():
        raise KekaError(f"Already tracking {t['label']!r} since {t['started_at']}. Finish it with keka_finish_work first.")
    t = {"label": label.strip(), "started_at": datetime.now().replace(second=0, microsecond=0).isoformat()}
    TIMER_FILE.write_text(json.dumps(t))
    return _dump({"started": t})


@mcp.tool()
def keka_work_status() -> str:
    """Show the work being tracked, if any, and how long it has run."""
    t = _timer()
    if not t:
        return _dump({"tracking": False})
    elapsed = round((datetime.now() - datetime.fromisoformat(t["started_at"])).total_seconds() / 60)
    return _dump({"tracking": True, **t, "elapsedMinutes": elapsed})


@mcp.tool()
def keka_finish_work(
    project_id: str, task_name: str, comment: str = "", minutes: int | None = None, confirm: bool = False
) -> str:
    """Finish the tracked work: create a task named task_name in the project, then add a time
    entry on it from the saved start time. minutes defaults to the time elapsed since the start.
    Without confirm=True nothing is sent. The timer is cleared only after both calls succeed."""
    t = _timer()
    if not t:
        raise KekaError("No work is being tracked. Call keka_start_work first.")
    start = datetime.fromisoformat(t["started_at"])
    minutes = minutes or max(1, round((datetime.now() - start).total_seconds() / 60))
    day, start_time = start.date().isoformat(), f"{start:%H:%M}"
    entry = lambda task_id, send: keka_add_time_entry(  # noqa: E731
        project_id, task_id, minutes, day, comment, start_time=start_time, confirm=send)
    if not confirm:
        return _dump({"sent": False, "task": json.loads(keka_add_task(project_id, task_name, comment, day)),
                      "entry": json.loads(entry("00000000-0000-0000-0000-000000000000", False))})  # real id comes from the task
    task_id = t.get("task_id")  # kept after a failed entry so a retry does not create the task twice
    if not task_id:
        task_id = json.loads(keka_add_task(project_id, task_name, comment, day, confirm=True))["response"]["data"]
        TIMER_FILE.write_text(json.dumps({**t, "task_id": task_id}))
    result = json.loads(entry(task_id, True))
    TIMER_FILE.unlink()
    return _dump({"sent": True, "taskId": task_id, "minutes": minutes, "entry": result})


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
