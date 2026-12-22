"""Row-level filtering over the fake HR data (tenants/contoso/systems/fake-contoso/hr). Stdlib only.

Callers are keyed by `preferred_username` (realm contoso; usernames can't be edited there) and their `groups`.
Every function takes the identity from the validated token, never from tool arguments.
"""

import json
import os
from datetime import date
from pathlib import Path

DATA = Path(os.environ.get("HR_DATA", Path(__file__).resolve().parent / "data"))


def _load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


EMPLOYEES = {e["username"]: e for e in _load("employees.json")}
ABSENCES = _load("absences.json")
BANDS = _load("salary_bands.json")


class Forbidden(Exception):
    """The caller's token doesn't allow this tool."""


BOOKED = []  # absences a workflow booked: this process's own store, gone on restart


def _rows(usernames):
    return [{**a, "name": EMPLOYEES[a["employee"]]["name"], "team": EMPLOYEES[a["employee"]]["team"]}
            for a in ABSENCES + BOOKED if a["employee"] in usernames]


def my_absences(user):
    return _rows({user})


def reports(user):
    """The usernames whose manager is `user`, from the HR data."""
    return {u for u, e in EMPLOYEES.items() if e["manager"] == user}


def team_absences(user, groups):
    """Group `hr` sees every team; anyone else sees their direct reports (HR data), and has none or is refused."""
    if "hr" in groups:
        return _rows(set(EMPLOYEES))
    if reports(user):
        return _rows(reports(user))
    raise Forbidden("get_team_absences needs group hr or direct reports")


def salary_bands(groups):
    if groups & {"hr", "finance"}:
        return BANDS
    raise Forbidden("get_salary_bands needs group hr or finance")


def book_absence(user, groups, employee, start, end, requester, approver):
    """Books an approved vacation for `employee` (the same dates again: the same row). The caller is the approver
    (the workflow runs on as them): group `hr`, or the employee's manager."""
    if not ("hr" in groups or EMPLOYEES.get(employee, {}).get("manager") == user):
        raise Forbidden("book_absence: only hr, or the employee's own manager")
    if approver != user:
        raise Forbidden("book_absence: the approver is the caller")
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError):
        raise ValueError("start and end must be dates (YYYY-MM-DD)") from None
    if last < first:
        raise ValueError("end is before start")
    for who in (employee, requester, approver):
        if who not in EMPLOYEES:
            raise ValueError(f"unknown employee {who!r}")
    if approver == requester:
        raise ValueError("the approver must be someone other than the requester")
    again = next((r for r in BOOKED if (r["employee"], r["from"], r["to"]) == (employee, first.isoformat(), last.isoformat())), None)
    if again:  # a retried booking is the same booking
        return again
    row = {"id": f"ABS-{len(ABSENCES) + len(BOOKED) + 1}", "employee": employee, "type": "vacation",
           "from": first.isoformat(), "to": last.isoformat(), "status": "approved"}
    BOOKED.append(row)
    return row
