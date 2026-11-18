"""Row-level filtering over the fake HR data (data/fake-contoso/hr). Stdlib only.

Callers are keyed by `preferred_username` (realm contoso; usernames can't be edited there).
Every function takes the identity from the validated token, never from tool arguments.
"""

import json
import os
from pathlib import Path

DATA = Path(os.environ.get("HR_DATA", Path(__file__).resolve().parent / "data"))


def _load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


EMPLOYEES = {e["username"]: e for e in _load("employees.json")}
ABSENCES = _load("absences.json")
BANDS = _load("salary_bands.json")


class Forbidden(Exception):
    """The caller's token doesn't allow this tool."""


def _rows(usernames):
    return [{**a, "name": EMPLOYEES[a["employee"]]["name"], "team": EMPLOYEES[a["employee"]]["team"]}
            for a in ABSENCES if a["employee"] in usernames]


def my_absences(user):
    return _rows({user})


def team_absences(user, roles):
    """`hr` sees every team; a `manager` sees their direct reports only."""
    if "hr" in roles:
        return _rows(set(EMPLOYEES))
    if "manager" in roles:
        return _rows({u for u, e in EMPLOYEES.items() if e["manager"] == user})
    raise Forbidden("get_team_absences needs role manager or hr")


def salary_bands(roles):
    if roles & {"hr", "finance"}:
        return BANDS
    raise Forbidden("get_salary_bands needs role hr or finance")
