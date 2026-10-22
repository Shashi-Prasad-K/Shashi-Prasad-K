#!/usr/bin/env python3
"""Fetch current-sprint + Retrospective sprint issues (and their subtasks) from Jira Cloud.

Standard library only, so it runs on any machine with python3.

Credentials come from environment variables JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN,
or from a dotenv-style file passed with --env-file (only those three keys are read).
Never commit credentials.

Usage:
  python3 fetch_jira.py --env-file "~/Uvation report/.env" --out jira_raw_2026-10-22.json
"""
import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

PROJECTS = ["MT", "MR", "USP", "ID", "ATLAS", "PULSE", "UC", "AFVU"]
# Stale sprints that still show as active/future in Jira and must be ignored.
IGNORE_SPRINTS = {"MAR Sprint 1", "MAR Sprint 2", "USP_Sprint_02 | 2025_07_20"}
RETRO_RE = re.compile(r"retrospective", re.I)

BASE_FIELDS = [
    "summary", "status", "assignee", "reporter", "duedate", "timeoriginalestimate",
    "timeestimate", "timespent", "aggregatetimespent", "aggregatetimeoriginalestimate",
    "created", "updated", "resolutiondate", "issuetype", "parent", "priority", "labels",
    "issuelinks", "project", "worklog", "components", "fixVersions",
]


def load_creds(env_file):
    creds = {k: os.environ.get(k) for k in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")}
    if env_file:
        with open(os.path.expanduser(env_file), encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"^\s*(JIRA_BASE_URL|JIRA_EMAIL|JIRA_API_TOKEN)\s*=\s*(.*?)\s*$", line)
                if m:
                    creds[m.group(1)] = m.group(2).strip('"').strip("'")
    missing = [k for k, v in creds.items() if not v]
    if missing:
        sys.exit(f"Missing Jira credentials: {', '.join(missing)}")
    creds["JIRA_BASE_URL"] = creds["JIRA_BASE_URL"].rstrip("/")
    return creds


class Jira:
    def __init__(self, creds):
        self.base = creds["JIRA_BASE_URL"]
        tok = base64.b64encode(f"{creds['JIRA_EMAIL']}:{creds['JIRA_API_TOKEN']}".encode()).decode()
        self.headers = {"Authorization": f"Basic {tok}", "Accept": "application/json",
                        "Content-Type": "application/json"}

    def req(self, method, path, params=None, body=None, ok404=False):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(5):
            r = urllib.request.Request(url, data=data, method=method, headers=self.headers)
            try:
                with urllib.request.urlopen(r, timeout=60) as resp:
                    return json.loads(resp.read().decode() or "null")
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(int(e.headers.get("Retry-After", 2 ** attempt)))
                    continue
                if ok404 and e.code in (400, 404):
                    return None
                raise RuntimeError(f"{method} {path} -> {e.code}: {e.read()[:300]!r}")
        raise RuntimeError(f"{method} {path} failed after retries")

    def get(self, path, **params):
        return self.req("GET", path, params=params)

    def paged_agile(self, path, key="values", **params):
        out, start = [], 0
        while True:
            page = self.req("GET", path, params={**params, "startAt": start, "maxResults": 50}, ok404=True)
            if not page:
                return out
            vals = page.get(key, [])
            out.extend(vals)
            if page.get("isLast", True) or not vals:
                return out
            start += len(vals)

    def search(self, jql, fields, expand="changelog"):
        issues, token = [], None
        while True:
            body = {"jql": jql, "fields": fields, "maxResults": 100, "expand": expand}
            if token:
                body["nextPageToken"] = token
            page = self.req("POST", "/rest/api/3/search/jql", body=body)
            issues.extend(page.get("issues", []))
            token = page.get("nextPageToken")
            if not token or page.get("isLast"):
                return issues


def parse_date(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tz", default="Asia/Kathmandu")
    ap.add_argument("--date", help="report date YYYY-MM-DD (default: today in --tz)")
    a = ap.parse_args()
    tz = ZoneInfo(a.tz)
    today = dt.date.fromisoformat(a.date) if a.date else dt.datetime.now(tz).date()
    j = Jira(load_creds(a.env_file))

    fields_meta = j.get("/rest/api/3/field")
    sprint_field = next((f["id"] for f in fields_meta
                         if (f.get("schema") or {}).get("custom") == "com.pyxis.greenhopper.jira:gh-sprint"), None)
    flagged_field = next((f["id"] for f in fields_meta if f.get("name") == "Flagged"), None)
    fields = BASE_FIELDS + [f for f in (sprint_field, flagged_field) if f]

    sprints, boards_seen = {}, {}
    for pk in PROJECTS:
        boards = j.paged_agile("/rest/agile/1.0/board", projectKeyOrId=pk)
        for b in boards:
            boards_seen.setdefault(pk, []).append({"id": b["id"], "name": b["name"], "type": b.get("type")})
            if b.get("type") != "scrum":
                continue
            for s in j.paged_agile(f"/rest/agile/1.0/board/{b['id']}/sprint", state="active,future"):
                name = s.get("name", "").strip()
                if name in IGNORE_SPRINTS:
                    continue
                sd, ed = parse_date(s.get("startDate")), parse_date(s.get("endDate"))
                covers = bool(sd and ed and sd.astimezone(tz).date() <= today <= ed.astimezone(tz).date())
                retro = bool(RETRO_RE.search(name))
                if covers or retro:
                    s["_projects"] = sorted(set(sprints.get(s["id"], {}).get("_projects", [])) | {pk})
                    s["_kind"] = "retrospective" if retro else "current"
                    s["_board"] = b["name"]
                    sprints[s["id"]] = s

    issues = {}
    if sprints:
        ids = ",".join(str(i) for i in sprints)
        proj = ",".join(PROJECTS)
        for it in j.search(f"project in ({proj}) AND sprint in ({ids}) ORDER BY key", fields):
            issues[it["key"]] = it
        parents = sorted(issues)
        for i in range(0, len(parents), 50):
            chunk = ",".join(parents[i:i + 50])
            for it in j.search(f"parent in ({chunk}) ORDER BY key", fields):
                it["_via_parent"] = True
                issues.setdefault(it["key"], it)

    # Issues touched today that are no longer in scope (e.g. moved out of the sprint today).
    touched = []
    if sprints:
        names = {s["name"] for s in sprints.values()}
        proj = ",".join(PROJECTS)
        for it in j.search(f'project in ({proj}) AND updated >= "{today.isoformat()}" ORDER BY key', fields):
            if it["key"] in issues:
                continue
            for h in (it.get("changelog") or {}).get("histories", []):
                if parse_date(h["created"]).astimezone(tz).date() != today:
                    continue
                for ch in h.get("items", []):
                    if ch.get("field") == "Sprint" and any(n in (ch.get("fromString") or "") for n in names):
                        touched.append(it)
                        break
                else:
                    continue
                break

    # Complete worklogs where the inline list was truncated (inline max is 20).
    for it in issues.values():
        wl = it["fields"].get("worklog") or {}
        if wl.get("total", 0) > len(wl.get("worklogs", [])):
            full = j.get(f"/rest/api/3/issue/{it['key']}/worklog", maxResults=5000)
            it["fields"]["worklog"] = full

    out = {
        "generated_at": dt.datetime.now(tz).isoformat(),
        "report_date": today.isoformat(),
        "tz": a.tz,
        "jira_base_url": j.base,
        "projects": PROJECTS,
        "sprint_field": sprint_field,
        "flagged_field": flagged_field,
        "boards": boards_seen,
        "sprints": list(sprints.values()),
        "issues": list(issues.values()),
        "removed_today": touched,
    }
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print(f"report_date={today} sprints={len(sprints)} issues={len(issues)} -> {a.out}")
    for s in sprints.values():
        print(f"  [{s['_kind']}] {s['name']} ({s.get('state')}) {s.get('startDate','')[:10]}..{s.get('endDate','')[:10]} projects={s['_projects']}")


if __name__ == "__main__":
    main()
