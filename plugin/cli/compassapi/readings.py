"""Saved readings: save a token reading on this machine, list the saved ones, load one, compare two, and read an old period again.

A saved reading is the JSON of `tokens.Reading.as_dict()` plus `schema`,
`saved_at`, `label`, `scope` (`project` or `all-compass`) and the Compass
`version` and `commit` of the project's vault (None when it has none). It
lives in `<Compass home>/token-readings/<project key>/<id>.json`, where
Compass home is `sessionslib.compass_home()` and the project key is the key of
the project's main checkout, so a linked worktree and its main checkout share
their readings. A reading of every project goes under the key `all-compass`.
The id is the UTC save time `YYYYMMDD-HHMMSS`, with `-2`, `-3` added for a
second save in the same second. The file holds no path, session id or message
text; text a person chose for their own skills and agents reads "your own".

`save(reading, project, label=None)` returns the id. `listing(project)` lists
the saved readings of the project and of every project, oldest first; a file
that does not parse, lacks a field of the format or has a higher `schema` than
this module reads lists as damaged and never stops the listing. `load(project,
id)` returns one reading with its `id`; the id `latest` names the newest that
is not damaged. `fresh(old, project)` reads the days and scope of a saved
reading again with the current counting method; with `same_period` the new
period ends where the old one ended.

`compare(old, new)` sets two readings side by side. For each reading it gives
the id, label, period, scope, Compass version, method, sessions, requests,
exact totals and cost. For each group and part it gives, old and new, the
tokens and the cost per 1,000 requests, so periods of different activity
compare; for a part also the percent of requests that carried it and the tokens
per carrying request, so a part that loaded less often differs from a part that
got smaller. A part in one reading only is `new` or `gone`. The lowest and
highest day of the Compass text share in each reading show the ordinary daily
variation a change is weighed against. Warnings name a difference of method
(the comparison then mixes a change in Compass with a change in counting), of
scope, an overlap of the two periods, and a model with no price.
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import sessionslib
import vaultlib
from compassapi import parts, tokens

SCHEMA = 1
SUBDIR = "token-readings"
ALL_KEY = "all-compass"
SCOPE_PROJECT = "project"
SCOPE_ALL = "all-compass"
MAX_LABEL = 80
LATEST = "latest"

_ID = re.compile(r"^(\d{8}-\d{6})(?:-(\d+))?$")
_FIELD_VALUE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
_REQUIRED = {"schema": int, "method": int, "sessions": int, "days": int,
             "scope": str, "period": dict, "totals": dict, "by_group": dict,
             "by_part": list, "by_day": list}
_DIGITS = 6


class ReadingError(Exception):
    """A saved reading cannot be used. The message never holds text the
    person typed."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _project_root(project: Union[str, Path]) -> Path:
    """The main checkout of the project holding `project`: the folder above
    the nearest `.compass` vault, or `project` itself when it has none."""
    try:
        base = vaultlib.find_vault_root(project, honor_env=False).parent
    except FileNotFoundError:
        base = Path(project).resolve()
    return sessionslib.main_checkout(base)


def _folder(project: Union[str, Path], scope: str) -> Path:
    key = ALL_KEY if scope == SCOPE_ALL else sessionslib.project_key(
        _project_root(project))
    return sessionslib.compass_home() / SUBDIR / key


def check_label(label: Any) -> Optional[str]:
    """`label` when it is None or at most `MAX_LABEL` printable ASCII
    characters; raises `ReadingError` otherwise."""
    if label is None:
        return None
    if not isinstance(label, str) or len(label) > MAX_LABEL \
            or not all(32 <= ord(char) < 127 for char in label):
        raise ReadingError("a label is at most %d printable ASCII characters"
                           % MAX_LABEL)
    return label


def _plugin_fields(project: Union[str, Path]) -> Tuple[Optional[str], Optional[str]]:
    """The Compass `version` and `commit` of the project's vault, each None
    when absent or not made of letters, digits and `._+-`."""
    try:
        _, vault = sessionslib.project_of(project)
        text = (Path(vault) / "meta" / "plugin.yaml").read_bytes().decode(
            "utf-8-sig", errors="replace")
    except OSError:
        return None, None
    found: Dict[str, Optional[str]] = {}
    for name in ("version", "commit"):
        match = re.search(r"^[ \t]*%s[ \t]*:[ \t]*(\S+)[ \t\r]*$" % name, text,
                          re.MULTILINE)
        value = match.group(1).strip("'\"") if match else None
        found[name] = value if value and _FIELD_VALUE.match(value) else None
    return found["version"], found["commit"]


def snapshot(reading: "tokens.Reading", project: Union[str, Path],
             label: Optional[str] = None) -> Dict[str, Any]:
    """The reading as the dictionary a save writes: its `as_dict()` and the
    fields of the format."""
    version, commit = _plugin_fields(project)
    data: Dict[str, Any] = {"schema": SCHEMA,
                            "saved_at": _utcnow().isoformat(),
                            "label": check_label(label),
                            "scope": SCOPE_ALL if reading.all_compass
                            else SCOPE_PROJECT,
                            "version": version, "commit": commit}
    data.update(reading.as_dict())
    return data


def save(reading: "tokens.Reading", project: Union[str, Path],
         label: Optional[str] = None) -> str:
    """Write the reading to Compass home and return its id. The file is
    written under a temporary name and renamed."""
    data = snapshot(reading, project, label)
    folder = _folder(project, data["scope"])
    folder.mkdir(parents=True, exist_ok=True)
    stamp = _utcnow().strftime("%Y%m%d-%H%M%S")
    number = 1
    while True:
        reading_id = stamp if number == 1 else "%s-%d" % (stamp, number)
        target = folder / (reading_id + ".json")
        if not target.exists():
            break
        number += 1
    temporary = folder / ("." + reading_id + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1)
        handle.write("\n")
    os.replace(temporary, target)
    return reading_id


def _problem(data: Any) -> Optional[str]:
    """Why a parsed file is not a reading this module reads, or None."""
    if not isinstance(data, dict):
        return "damaged"
    schema = data.get("schema")
    if not isinstance(schema, int) or isinstance(schema, bool):
        return "damaged"
    if schema > SCHEMA:
        return "damaged: it has schema %d, and this Compass reads up to %d" % (
            schema, SCHEMA)
    for name, kind in _REQUIRED.items():
        if not isinstance(data.get(name), kind) \
                or isinstance(data.get(name), bool):
            return "damaged"
    requests = data["totals"].get("requests")
    if not isinstance(requests, int) or isinstance(requests, bool):
        return "damaged"
    if not all(isinstance(row, dict) and isinstance(row.get("group"), str)
               and isinstance(row.get("part"), str)
               and isinstance(row.get("tokens"), dict)
               for row in data["by_part"]):
        return "damaged"
    if not all(isinstance(row, dict) and isinstance(row.get("day"), str)
               and isinstance(row.get("groups"), dict)
               for row in data["by_day"]):
        return "damaged"
    if not all(isinstance(row, dict) for row in data["by_group"].values()) \
            or not isinstance(data["period"].get("from", ""), (str, type(None))) \
            or not isinstance(data["period"].get("to", ""), (str, type(None))):
        return "damaged"
    return None


def _read_file(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None, "damaged"
    problem = _problem(data)
    return (None, problem) if problem else (data, None)


def _order(reading_id: str) -> Tuple[str, int]:
    match = _ID.match(reading_id)
    return (match.group(1), int(match.group(2) or 1)) if match else (reading_id, 0)


def _folders(project: Union[str, Path]) -> List[Path]:
    return [_folder(project, SCOPE_PROJECT), _folder(project, SCOPE_ALL)]


def listing(project: Union[str, Path]) -> List[Dict[str, Any]]:
    """The saved readings of the project and of every project, oldest first.
    A row has `id`, `damaged` and, for a reading that reads, `label`,
    `saved_at`, `scope`, `days`, `period`, `method`, `version`, `requests` and
    `cost_usd`; a damaged row has `reason`."""
    rows = []
    for folder in _folders(project):
        try:
            names = sorted(p for p in folder.glob("*.json") if p.is_file())
        except OSError:
            continue
        for path in names:
            if not _ID.match(path.stem):
                continue
            data, problem = _read_file(path)
            if data is None:
                rows.append({"id": path.stem, "damaged": True,
                             "reason": problem})
                continue
            rows.append({
                "id": path.stem, "damaged": False,
                "label": data.get("label"), "saved_at": data.get("saved_at"),
                "scope": data["scope"], "days": data["days"],
                "period": data["period"], "method": data["method"],
                "version": data.get("version"),
                "requests": data["totals"]["requests"],
                "cost_usd": data.get("cost_usd")})
    rows.sort(key=lambda row: _order(row["id"]))
    return rows


def load(project: Union[str, Path], reading_id: str) -> Dict[str, Any]:
    """The saved reading `reading_id` (`latest` for the newest that is not
    damaged), with its `id`. Raises `ReadingError` when there is none, the id
    is not a reading id, or the file is damaged or of a higher schema."""
    if reading_id == LATEST:
        found = [row["id"] for row in listing(project) if not row["damaged"]]
        if not found:
            raise ReadingError("no saved reading")
        reading_id = found[-1]
    elif not isinstance(reading_id, str) or not _ID.match(reading_id):
        raise ReadingError("that is not the id of a saved reading")
    for folder in _folders(project):
        path = folder / (reading_id + ".json")
        if not path.is_file():
            continue
        data, problem = _read_file(path)
        if data is None:
            raise ReadingError("that reading is %s" % problem)
        data["id"] = reading_id
        return data
    raise ReadingError("no saved reading with that id")


def _time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def fresh(old: Dict[str, Any], project: Union[str, Path],
          same_period: bool = False) -> "tokens.Reading":
    """Read the sessions again for the days and scope of the saved reading
    `old`: the last `days` days up to now, or with `same_period` up to the end
    of the old period, so only the method and the files that have gone differ."""
    end = _time(old["period"].get("to")) if same_period else None
    if same_period and end is None:
        raise ReadingError("that reading is damaged")
    try:
        return tokens.read_project(project, days=old["days"],
                                   all_compass=old["scope"] == SCOPE_ALL,
                                   now=end)
    except (ValueError, OverflowError):
        raise ReadingError("that reading is damaged") from None


def _printable(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._:/@-]", "?", str(name)[:60])


def _per_1000(value: Optional[float], requests: int) -> Optional[float]:
    if value is None or requests <= 0:
        return None
    return round(value * 1000.0 / requests, _DIGITS)


def _group_side(data: Dict[str, Any], name: str) -> Dict[str, Any]:
    row = data["by_group"].get(name) or {}
    requests = data["totals"]["requests"]
    tokens_total = (row.get("tokens") or {}).get("total")
    return {"cost_share": row.get("cost_share"),
            "token_share": row.get("token_share"),
            "tokens_per_1000": _per_1000(tokens_total, requests),
            "cost_per_1000": _per_1000(row.get("cost_usd"), requests)}


def _part_side(data: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    requests = data["totals"]["requests"]
    carried = row.get("requests") or 0
    total = row["tokens"].get("total") or 0
    return {
        "tokens_per_1000": _per_1000(total, requests),
        "cost_per_1000": _per_1000(row.get("cost_usd"), requests),
        "carried_percent": (round(100.0 * carried / requests, _DIGITS)
                            if requests > 0 else None),
        "tokens_per_carrying_request": (round(total / carried, _DIGITS)
                                        if carried > 0 else None)}


def _change(old: Optional[Dict[str, Any]],
            new: Optional[Dict[str, Any]]) -> Dict[str, float]:
    def figure(side: Optional[Dict[str, Any]], key: str) -> float:
        return (side or {}).get(key) or 0.0

    return {key: round(figure(new, key) - figure(old, key), _DIGITS)
            for key in ("tokens_per_1000", "cost_per_1000")}


def _day_range(data: Dict[str, Any]) -> Optional[Dict[str, Dict[str, Any]]]:
    """The days of the lowest and highest Compass text share of cost (of
    tokens when no request is priced), or None when the reading has no day."""
    found = []
    for day in data["by_day"]:
        groups = day["groups"]
        key = "tokens" if day.get("cost_usd") is None else "cost_usd"
        whole = sum((g.get(key) or 0.0) for g in groups.values())
        if whole <= 0:
            continue
        mine = (groups.get(parts.GROUP_COMPASS) or {}).get(key) or 0.0
        found.append((mine / whole, day["day"]))
    if not found:
        return None
    low, high = min(found), max(found)
    return {"low": {"day": low[1], "share": round(low[0], _DIGITS)},
            "high": {"day": high[1], "share": round(high[0], _DIGITS)}}


def _head(data: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": data.get("id"), "label": data.get("label"),
            "period": data["period"], "days": data["days"],
            "scope": data["scope"], "version": data.get("version"),
            "method": data["method"], "sessions": data["sessions"],
            "requests": data["totals"]["requests"], "totals": data["totals"],
            "cost_usd": data.get("cost_usd")}


def _overlap(old: Dict[str, Any], new: Dict[str, Any]) -> Optional[List[str]]:
    """The UTC days the two periods share, None when they share none."""
    spans = []
    for data in (old, new):
        start, end = _time(data["period"].get("from")), _time(
            data["period"].get("to"))
        if start is None or end is None:
            return None
        spans.append((start, end))
    start = max(spans[0][0], spans[1][0])
    end = min(spans[0][1], spans[1][1])
    if start >= end:
        return None
    days = []
    day = start.astimezone(timezone.utc).date()
    last = (end - timedelta(microseconds=1)).astimezone(timezone.utc).date()
    while day <= last:
        days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def _warnings(old: Dict[str, Any], new: Dict[str, Any],
              same_period: bool) -> List[Dict[str, str]]:
    found = []
    if old["method"] != new["method"]:
        found.append({"kind": "method", "text": (
            "The counting method differs (old %d, new %d), so the difference "
            "mixes a change in Compass with a change in counting."
            % (old["method"], new["method"]))})
    if not same_period:
        shared = _overlap(old, new)
        if shared:
            span = shared[0] if len(shared) == 1 else "%s to %s" % (
                shared[0], shared[-1])
            found.append({"kind": "overlap", "text": (
                "The periods overlap on %d day%s (%s), so their figures share "
                "requests." % (len(shared), "" if len(shared) == 1 else "s",
                               span))})
    if old["scope"] != new["scope"]:
        found.append({"kind": "scope", "text": (
            "The scopes differ (old %s, new %s), so the readings cover "
            "different projects." % (old["scope"], new["scope"]))})
    unpriced = sorted({_printable(m) for data in (old, new)
                       for m in data.get("unpriced_models") or []})
    for model in unpriced:
        found.append({"kind": "price", "text": (
            "No price for model %s; its tokens are counted and add no cost."
            % model)})
    return found


def compare(old: Dict[str, Any], new: Dict[str, Any],
            same_period: bool = False) -> Dict[str, Any]:
    """Set the saved reading `old` beside `new` (a saved reading or a
    `snapshot`), as the dictionary the module doc describes: `old` and `new`
    heads, `groups`, `parts` (the largest change in cost per 1,000 requests
    first), `days` and `warnings` (each `{kind, text}`)."""
    names = list(old["by_group"]) + [n for n in new["by_group"]
                                     if n not in old["by_group"]]
    groups = {name: {"old": _group_side(old, name),
                     "new": _group_side(new, name)} for name in names}
    old_rows = {(r["group"], r["part"]): r for r in old["by_part"]}
    new_rows = {(r["group"], r["part"]): r for r in new["by_part"]}
    rows = []
    for key in list(old_rows) + [k for k in new_rows if k not in old_rows]:
        before = _part_side(old, old_rows[key]) if key in old_rows else None
        after = _part_side(new, new_rows[key]) if key in new_rows else None
        status = "changed" if before and after else (
            "new" if after else "gone")
        rows.append({"group": key[0], "part": key[1], "status": status,
                     "old": before, "new": after,
                     "change": _change(before, after)})
    rows.sort(key=lambda r: (-abs(r["change"]["cost_per_1000"]),
                             -abs(r["change"]["tokens_per_1000"]),
                             r["group"], r["part"]))
    return {"old": _head(old), "new": _head(new), "groups": groups,
            "parts": rows,
            "days": {"old": _day_range(old), "new": _day_range(new)},
            "warnings": _warnings(old, new, same_period),
            "same_period": same_period}
