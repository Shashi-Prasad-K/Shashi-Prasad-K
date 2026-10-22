#!/usr/bin/env python3
"""Turn raw Jira JSON (from fetch_jira.py) into per-project facts for the daily report.

Outputs:
  <out>.json  structured facts (also consumed by render.py for the clarification document)
  <out>.md    readable fact sheet used to write the narrative (report content JSON)

Everything here is derived from Jira data only. Dates are never invented: a missing due
date is reported as "no due date".
"""
import argparse
import datetime as dt
import json
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

DISPLAY_NAMES = {
    "MT": "Web Marketplace",
    "MR": "Web Marketing",
    "USP": "Web USP – Uvation Services Platform",
    "ID": "Web Identity",
    "ATLAS": "Uvation Atlas",
    "PULSE": "Uvation Pulse",
}


def pd(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def hrs(sec):
    if sec is None:
        return None
    h = sec / 3600
    return round(h, 1) if h % 1 else int(h)


def fmt_d(d):
    return d.strftime("%-d %b %Y") if d else "no due date"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("raw")
    ap.add_argument("--out", required=True, help="output path prefix")
    a = ap.parse_args()
    raw = json.load(open(a.raw, encoding="utf-8"))
    tz = ZoneInfo(raw["tz"])
    today = dt.date.fromisoformat(raw["report_date"])
    sf = raw.get("sprint_field")
    ff = raw.get("flagged_field")
    sprint_by_id = {s["id"]: s for s in raw["sprints"]}
    base = raw["jira_base_url"]

    def local_date(s):
        d = pd(s)
        return d.astimezone(tz).date() if d else None

    def issue_facts(it):
        f = it["fields"]
        key = it["key"]
        status = f["status"]["name"]
        cat = f["status"]["statusCategory"]["key"]  # new / indeterminate / done
        due = dt.date.fromisoformat(f["duedate"]) if f.get("duedate") else None
        orig, spent = f.get("timeoriginalestimate"), f.get("timespent")
        sprints = [s for s in (f.get(sf) or []) if isinstance(s, dict)] if sf else []
        in_scope = [s for s in sprints if s.get("id") in sprint_by_id]
        today_events, logged_today = [], defaultdict(int)
        for h in (it.get("changelog") or {}).get("histories", []):
            if local_date(h["created"]) != today:
                continue
            who = (h.get("author") or {}).get("displayName", "?")
            for ch in h.get("items", []):
                fld = ch.get("field")
                if fld in ("status", "Sprint", "duedate", "assignee", "timeoriginalestimate",
                           "resolution", "summary", "priority", "Flagged", "Link", "issuetype"):
                    today_events.append({"field": fld, "from": ch.get("fromString"),
                                         "to": ch.get("toString"), "by": who})
        for w in (f.get("worklog") or {}).get("worklogs", []):
            if local_date(w.get("started")) == today:
                logged_today[(w.get("author") or {}).get("displayName", "?")] += w.get("timeSpentSeconds", 0)
        blocked_by, blocks = [], []
        for l in f.get("issuelinks") or []:
            t = l.get("type", {})
            if "inwardIssue" in l and "block" in t.get("inward", "").lower():
                o = l["inwardIssue"]
                if o["fields"]["status"]["statusCategory"]["key"] != "done":
                    blocked_by.append(f"{o['key']} ({o['fields']['status']['name']})")
            if "outwardIssue" in l and "block" in t.get("outward", "").lower():
                o = l["outwardIssue"]
                if o["fields"]["status"]["statusCategory"]["key"] != "done":
                    blocks.append(f"{o['key']} ({o['fields']['status']['name']})")
        open_ = cat != "done"
        return {
            "key": key,
            "url": f"{base}/browse/{key}",
            "project": f["project"]["key"],
            "project_name": f["project"]["name"],
            "summary": f.get("summary", ""),
            "type": f["issuetype"]["name"],
            "subtask": bool(f["issuetype"].get("subtask")),
            "parent": (f.get("parent") or {}).get("key"),
            "status": status,
            "status_cat": cat,
            "assignee": (f.get("assignee") or {}).get("displayName") or "Unassigned",
            "priority": (f.get("priority") or {}).get("name"),
            "due": due.isoformat() if due else None,
            "estimate_h": hrs(orig),
            "logged_h": hrs(spent),
            "remaining_h": hrs(f.get("timeestimate")),
            "created": str(local_date(f.get("created"))),
            "updated": str(local_date(f.get("updated"))),
            "resolved": str(local_date(f.get("resolutiondate"))) if f.get("resolutiondate") else None,
            "sprints": [s["name"] for s in in_scope],
            "sprint_kinds": sorted({sprint_by_id[s["id"]]["_kind"] for s in in_scope}),
            "created_today": local_date(f.get("created")) == today,
            "resolved_today": local_date(f.get("resolutiondate")) == today,
            "today_events": today_events,
            "logged_today_h": {k: hrs(v) for k, v in logged_today.items()},
            "past_due": bool(open_ and due and due < today),
            "due_today": bool(open_ and due == today),
            "over_estimate": bool(orig and spent and spent > orig),
            "no_estimate": bool(open_ and not orig),
            "no_due": bool(open_ and not due),
            "flagged": bool(ff and f.get(ff)),
            "blocked_by": blocked_by,
            "blocks": blocks,
            "labels": f.get("labels") or [],
        }

    issues = [issue_facts(it) for it in raw["issues"]]
    removed = [issue_facts(it) for it in raw.get("removed_today", [])]
    by_proj = defaultdict(list)
    for i in issues:
        by_proj[i["project"]].append(i)

    projects = []
    for pk in raw["projects"]:
        items = by_proj.get(pk, [])
        rem = [r for r in removed if r["project"] == pk]
        if not items and not rem:
            projects.append({"key": pk, "name": DISPLAY_NAMES.get(pk, pk), "empty": True,
                             "boards": raw["boards"].get(pk, [])})
            continue
        name = DISPLAY_NAMES.get(pk) or (items or rem)[0]["project_name"]
        sprint_stats = []
        for s in raw["sprints"]:
            members = [i for i in items if s["name"] in i["sprints"] and not i["subtask"]]
            if not members:
                continue
            sprint_stats.append({
                "name": s["name"], "kind": s["_kind"], "state": s.get("state"),
                "start": str(local_date(s.get("startDate"))) if s.get("startDate") else None,
                "end": str(local_date(s.get("endDate"))) if s.get("endDate") else None,
                "tickets": len(members),
                "by_status": dict(Counter(i["status"] for i in members).most_common()),
                "subtasks": len([i for i in items if i["subtask"] and (s["name"] in i["sprints"] or
                                 any(p["key"] == i["parent"] for p in members))]),
            })
        people = defaultdict(lambda: {"tickets": [], "est": 0, "logged": 0, "logged_today": 0})
        for i in items:
            p = people[i["assignee"]]
            p["tickets"].append(f"{i['key']} [{i['status']}]")
            p["est"] += i["estimate_h"] or 0
            p["logged"] += i["logged_h"] or 0
        for i in items:
            for who, h in i["logged_today_h"].items():
                people[who]["logged_today"] += h or 0
        upcoming = sorted(
            [i for i in items if i["status_cat"] != "done" and i["due"]
             and today <= dt.date.fromisoformat(i["due"]) <= today + dt.timedelta(days=21)],
            key=lambda i: i["due"])
        projects.append({
            "key": pk, "name": name, "empty": False,
            "sprints": sprint_stats,
            "created_today": [i["key"] for i in items if i["created_today"]],
            "resolved_today": [i["key"] for i in items if i["resolved_today"]],
            "changed_today": [i["key"] for i in items if i["today_events"]],
            "logged_today": [i["key"] for i in items if i["logged_today_h"]],
            "removed_today": rem,
            "past_due": [i["key"] for i in items if i["past_due"]],
            "due_today": [i["key"] for i in items if i["due_today"]],
            "over_estimate": [i["key"] for i in items if i["over_estimate"]],
            "no_estimate": [i["key"] for i in items if i["no_estimate"] and not i["subtask"]],
            "no_due": [i["key"] for i in items if i["no_due"] and not i["subtask"]],
            "blocked": [i["key"] for i in items if i["blocked_by"] or i["flagged"]],
            "upcoming_due": [(i["due"], i["key"]) for i in upcoming],
            "people": {k: {**v, "est": round(v["est"], 1), "logged": round(v["logged"], 1),
                           "logged_today": round(v["logged_today"], 1)} for k, v in people.items()},
            "issues": items,
        })

    # Clarification requests: open tickets past due, or any ticket over original estimate.
    clar = defaultdict(list)
    for i in issues:
        if i["past_due"] or i["over_estimate"]:
            reasons = []
            if i["past_due"]:
                days = (today - dt.date.fromisoformat(i["due"])).days
                reasons.append(f"Past due by {days} day{'s' if days != 1 else ''} (due {fmt_d(dt.date.fromisoformat(i['due']))})")
            if i["over_estimate"]:
                over = round((i["logged_h"] or 0) - (i["estimate_h"] or 0), 1)
                reasons.append(f"Over original estimate by {over:g}h ({i['logged_h']:g}h logged vs {i['estimate_h']:g}h)")
            clar[i["assignee"]].append({**i, "reasons": reasons})

    facts = {"report_date": raw["report_date"], "tz": raw["tz"], "projects": projects,
             "clarifications": {k: sorted(v, key=lambda x: x["key"]) for k, v in sorted(clar.items())}}
    json.dump(facts, open(a.out + ".json", "w", encoding="utf-8"), indent=1, default=str)

    # Readable fact sheet
    L = [f"# Facts for {raw['report_date']} ({raw['tz']})", ""]
    L.append("Sprints in scope: " + "; ".join(
        f"{s['name']} [{s['_kind']}, {s.get('state')}, {str(s.get('startDate',''))[:10]}..{str(s.get('endDate',''))[:10]}]"
        for s in raw["sprints"]))
    for p in projects:
        L += ["", f"## {p['key']} – {p['name']}"]
        if p["empty"]:
            L.append(f"No issues in current/Retrospective sprints. Boards: {p['boards']}")
            continue
        for s in p["sprints"]:
            L.append(f"- Sprint {s['name']} ({s['kind']}, {s['state']}, {s['start']}..{s['end']}): "
                     f"{s['tickets']} tickets {s['by_status']}; subtasks {s['subtasks']}")
        for lbl in ("created_today", "resolved_today", "changed_today", "logged_today", "past_due", "due_today",
                    "over_estimate", "no_estimate", "no_due", "blocked"):
            if p[lbl]:
                L.append(f"- {lbl}: {', '.join(p[lbl])}")
        for r in p["removed_today"]:
            L.append(f"- removed from sprint today: {r['key']} {r['summary']} ({r['assignee']}) events={r['today_events']}")
        if p["upcoming_due"]:
            L.append("- upcoming due (21d): " + ", ".join(f"{k} {d}" for d, k in p["upcoming_due"]))
        L.append("- people:")
        for who, v in sorted(p["people"].items()):
            L.append(f"  - {who}: est {v['est']}h, logged {v['logged']}h, today {v['logged_today']}h; {', '.join(v['tickets'])}")
        L.append("- issues:")
        for i in sorted(p["issues"], key=lambda x: x["key"]):
            flags = [k for k in ("past_due", "due_today", "over_estimate", "no_estimate", "no_due", "flagged",
                                 "created_today", "resolved_today") if i[k]]
            L.append(f"  - {i['key']}{' (sub of ' + i['parent'] + ')' if i['subtask'] else ''} [{i['type']}] "
                     f"{i['summary']} | {i['status']} | {i['assignee']} | due {i['due']} | est {i['estimate_h']}h "
                     f"logged {i['logged_h']}h | sprints {i['sprints']} | flags {flags}"
                     + (f" | blocked_by {i['blocked_by']}" if i['blocked_by'] else "")
                     + (f" | blocks {i['blocks']}" if i['blocks'] else "")
                     + (f" | today {i['today_events']}" if i['today_events'] else "")
                     + (f" | logged_today {i['logged_today_h']}" if i['logged_today_h'] else ""))
    L += ["", "## Clarification requests"]
    for who, items in facts["clarifications"].items():
        L.append(f"- {who}: " + "; ".join(f"{i['key']} ({' / '.join(i['reasons'])})" for i in items))
    open(a.out + ".md", "w", encoding="utf-8").write("\n".join(L) + "\n")
    print(f"wrote {a.out}.json and {a.out}.md")


if __name__ == "__main__":
    main()
