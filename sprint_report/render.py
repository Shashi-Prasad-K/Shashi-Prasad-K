#!/usr/bin/env python3
"""Render the Daily Sprint Status Report and the Clarification Requests document (.docx).

Layout mirrors reports/Daily_Sprint_Report_2026-10-21.docx:
  title 16pt bold; italic date line; project heading 14pt bold navy (#1F3A5F);
  section headings 11pt bold (spacing 10pt before / 4pt after); List Bullet items;
  9pt Table Grid tables with grey (#D9D9D9) bold header row; numbered "Next Day Focus" lines.

  python3 render.py report content.json  reports/Daily_Sprint_Report_<date>.docx
  python3 render.py clarifications facts.json reports/Clarification_Requests_<date>.docx

content.json schema:
{
  "date": "2026-10-22",
  "subtitle": "Current sprint & Retrospective",
  "projects": [{
     "title": "Web Marketplace (MT)",
     "highlights": ["..."],
     "risks": [["Risk","Impact","Mitigation / Action","Owner","ETA"], ...],      # data rows only
     "dependencies": [["Dependency","Status","Impact","Owner","Expected Date"], ...],
     "milestones": [["Key milestone", "Sprint end – 29 Oct 2026"], ...],         # [bold label, text]
     "resources": [["Resource","Utilisation","Performance","Action"], ...],
     "management": ["..."],
     "next_day": ["..."]
  }]
}
Empty optional sections (dependencies, management) are omitted; Risks and Resource tables are
always shown (a single "None" row when there is nothing to report).
"""
import datetime as dt
import json
import sys

from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
RISK_H = ["Risk", "Impact", "Mitigation / Action", "Owner", "ETA"]
DEP_H = ["Dependency", "Status", "Impact", "Owner", "Expected Date"]
RES_H = ["Resource", "Utilisation", "Performance", "Action"]


def nice_date(iso):
    return dt.date.fromisoformat(iso).strftime("%-d %b %Y")


def new_doc():
    d = Document()
    s = d.sections[0]
    s.page_width, s.page_height = 7772400, 10058400  # US Letter, as in the template
    s.left_margin = s.right_margin = 1143000
    s.top_margin = s.bottom_margin = 914400
    return d


def run(p, text, bold=None, italic=None, size=None, color=None):
    r = p.add_run(text)
    if bold:
        r.bold = True
    if italic:
        r.italic = True
    if size:
        r.font.size = Pt(size)
    if color is not None:
        r.font.color.rgb = color
    return r


def title(d, text, sub):
    run(d.add_paragraph(), text, bold=True, size=16)
    run(d.add_paragraph(), sub, italic=True)


def project_heading(d, text):
    run(d.add_paragraph(), text, bold=True, size=14, color=NAVY)


def section(d, text):
    p = d.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    run(p, text, bold=True, size=11)


def bullet(d, text, label=None):
    p = d.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(0)
    if label:
        run(p, label + ":", bold=True)
        run(p, " " + text)
    else:
        run(p, text)


def shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def table(d, header, rows, widths=None):
    rows = rows or [["None"] + [""] * (len(header) - 1)]
    t = d.add_table(rows=1 + len(rows), cols=len(header))
    t.style = "Table Grid"
    for c, h in zip(t.rows[0].cells, header):
        shade(c, "D9D9D9")
        run(c.paragraphs[0], h, bold=True, size=9)
    for r, data in zip(t.rows[1:], rows):
        for c, v in zip(r.cells, list(data) + [""] * (len(header) - len(data))):
            run(c.paragraphs[0], str(v), size=9)
    if widths:
        t.autofit = False
        for r in t.rows:
            for c, w in zip(r.cells, widths):
                c.width = Inches(w)
    d.add_paragraph()
    return t


def render_report(content_path, out):
    c = json.load(open(content_path, encoding="utf-8"))
    d = new_doc()
    title(d, "Daily Sprint Status Report",
          f"Date: {nice_date(c['date'])}  |  {c.get('subtitle', 'Current sprint & Retrospective')}")
    for n, p in enumerate(c["projects"], 1):
        project_heading(d, f"{n}. {p['title']}")
        section(d, "Key Highlights")
        for h in p.get("highlights") or ["No sprint ticket updated today."]:
            bullet(d, h)
        section(d, "Risks")
        table(d, RISK_H, p.get("risks"))
        if p.get("dependencies"):
            section(d, "Dependencies")
            table(d, DEP_H, p["dependencies"])
        if p.get("milestones"):
            section(d, "Upcoming Milestones")
            for label, text in p["milestones"]:
                bullet(d, text, label=label)
        section(d, "Resource Utilisation & Performance")
        table(d, RES_H, p.get("resources"))
        if p.get("management"):
            section(d, "Management Attention / Decisions Required")
            for m in p["management"]:
                bullet(d, m)
        if p.get("next_day"):
            section(d, "Next Day Focus")
            for i, x in enumerate(p["next_day"], 1):
                run(d.add_paragraph(), f"{i}. {x}")
        if n < len(c["projects"]):
            d.add_paragraph()
    d.save(out)
    print("wrote", out)


def render_clarifications(facts_path, out):
    f = json.load(open(facts_path, encoding="utf-8"))
    date_s = nice_date(f["report_date"])
    d = new_doc()
    people = f["clarifications"]
    if not people:
        title(d, "Clarification Requests", f"Date: {date_s}")
        run(d.add_paragraph(), "No ticket in the current or Retrospective sprints is past its due date "
                               "or over its original estimate.")
        d.save(out)
        print("wrote", out)
        return
    for n, (who, items) in enumerate(people.items()):
        if n:
            d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        title(d, "Clarification Request", f"Date: {date_s}  |  Current sprint & Retrospective")
        project_heading(d, who)
        p = d.add_paragraph()
        run(p, f"Hi {who.split()[0]}, the following ticket{'s are' if len(items) > 1 else ' is'} "
               "past the due date or over the original estimate in Jira. Please reply with the details "
               "requested below so the sprint plan stays accurate.")
        section(d, "Tickets")
        rows = []
        for i in items:
            due = nice_date(i["due"]) if i["due"] else "No due date"
            est = f"{i['estimate_h']:g}h" if i["estimate_h"] is not None else "No estimate"
            logged = f"{i['logged_h']:g}h" if i["logged_h"] is not None else "0h"
            rows.append([f"{i['key']} – {i['summary']}", i["status"], due, est, logged, "; ".join(i["reasons"])])
        table(d, ["Ticket", "Status", "Due Date", "Original Estimate", "Logged", "Reason"], rows,
              widths=[1.9, 0.8, 0.85, 0.75, 0.6, 1.1])
        section(d, "Clarification Needed")
        if any(i["past_due"] for i in items):
            bullet(d, "Past due: the reason for the delay, a revised due date you can commit to, and any blocker "
                      "or dependency holding the ticket.")
        if any(i["over_estimate"] for i in items):
            bullet(d, "Over estimate: why effort exceeded the estimate, and the remaining effort (hours) to complete.")
        bullet(d, "Whether the ticket should stay in the current sprint.")
        section(d, "Response")
        table(d, ["Ticket", "Reason / Blocker", "Revised Due Date", "Remaining Effort", "Stay in Sprint?"],
                    [[i["key"], "", "", "", ""] for i in items])
    d.save(out)
    print("wrote", out)


if __name__ == "__main__":
    mode, src, dst = sys.argv[1:4]
    {"report": render_report, "clarifications": render_clarifications}[mode](src, dst)
