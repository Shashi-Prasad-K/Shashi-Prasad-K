# Daily Sprint Status Report – runbook

Produces two Word files per day under `reports/`:

- `Daily_Sprint_Report_<YYYY-MM-DD>.docx`, in the same layout as `reports/Daily_Sprint_Report_2026-10-21.docx`
- `Clarification_Requests_<YYYY-MM-DD>.docx`, one page per assignee for tickets past their due date or over their original estimate

## Scope
- Projects: MT, MR, USP, ID, ATLAS, PULSE, UC, AFVU.
- Sprints: on each scrum board of those projects, the sprint whose start and end dates cover today (active or future). Add any sprint named "Retrospective". Ignore the stale sprints "MAR Sprint 1", "MAR Sprint 2" and "USP_Sprint_02 | 2025_07_20".
- Include all sub-tasks of in-scope issues.
- "Today" means the report date in Asia/Kathmandu.

## Steps
1. **Fetch** (Jira REST API, standard library only). Credentials are `JIRA_BASE_URL`, `JIRA_EMAIL` and `JIRA_API_TOKEN`. They live in `~/Uvation report/.env` on Shashi's Mac and must never be committed.
   ```
   python3 sprint_report/fetch_jira.py --env-file <.env> --out /tmp/jira_raw_<date>.json
   ```
2. **Analyse**
   ```
   python3 sprint_report/analyze.py /tmp/jira_raw_<date>.json --out /tmp/facts_<date>
   ```
   Read `/tmp/facts_<date>.md`.
3. **Write content**: create `/tmp/content_<date>.json` (schema in `render.py`). Order the projects MT, MR, USP, ID, ATLAS, PULSE, then UC and AFVU only if they have in-scope issues. Use these titles: "Web Marketplace (MT)", "Web Marketing (MR)", "Web USP – Uvation Services Platform (USP)", "Web Identity (ID)", "Uvation Atlas (ATLAS)", "Uvation Pulse (PULSE)". Use the Jira project name for any other project.
   - **Key Highlights**: today only. Include tickets created, closed, started, moved, re-dated, added to or removed from the sprint today, plus time logged today. End with one "Sprint status (<sprint>, <d>–<d> <Mon>): N tickets – x Done, y In Progress, …" line per sprint.
   - **Risks**: past-due tickets, tickets due today and not started, tickets over estimate, large estimates with little logged time, tickets missing an estimate or due date, blockers, and over-allocation. Each row is [Risk, Impact, Mitigation / Action, Owner, ETA].
   - **Dependencies**: only real blocking links, flags, or external parties named in tickets. Omit the section otherwise.
   - **Upcoming Milestones**: only real Jira dates (due dates, sprint end dates), using labels "Key milestone" or "Next Demo".
   - **Resource Utilisation & Performance**: one row per assignee, as [Resource, Utilisation, Performance, Action].
   - **Management Attention / Decisions Required**: only items that need a decision. Omit the section otherwise.
   - **Next Day Focus**: 2–3 numbered items.
   - No noise: skip unchanged or obvious items. **Never invent dates.** Write "no due date" when Jira has none. Every ticket key and number must come from the facts file.
4. **Render**
   ```
   python3 sprint_report/render.py report /tmp/content_<date>.json reports/Daily_Sprint_Report_<date>.docx
   python3 sprint_report/render.py clarifications /tmp/facts_<date>.json reports/Clarification_Requests_<date>.docx
   ```
5. **Verify**: run `pandoc -t plain` on both files. Check every key, date and count against the facts file.
6. **Deliver**: send both files to Shashi, copy them to `~/Uvation report/reports/` on the Mac when it is reachable, then commit and push to this repo.
