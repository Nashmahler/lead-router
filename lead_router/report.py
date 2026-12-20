"""Pipeline report and static dashboard. Every number comes from the SQL in queries/.

The dashboard is a single HTML file for GitHub Pages. It shows company-level facts,
scores, reps, drafts and run results only: no requester emails (never stored) and no secrets.
"""
import html
import json
from datetime import datetime, timezone

from .config import ROOT

QUERIES = ROOT / "queries"
REPORTS = [
    ("Leads by score band and rep", "leads_by_band_and_rep.sql"),
    ("Speed-to-lead (request to routed, minutes)", "speed_to_lead.sql"),
    ("Nurture rate", "nurture_rate.sql"),
    ("First-touch drafts", "approvals_by_status.sql"),
    ("Partner pipeline", "partner_pipeline.sql"),
    ("Partner deal registrations", "partner_registrations.sql"),
]


def run_query(conn, filename):
    cur = conn.execute((QUERIES / filename).read_text(encoding="utf-8"))
    columns = [d[0] for d in cur.description]
    return columns, [tuple(r) for r in cur.fetchall()]


def text_report(conn):
    out = []
    for title, filename in REPORTS:
        columns, rows = run_query(conn, filename)
        widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c))
                  for i, c in enumerate(columns)]
        out.append(f"== {title} ==")
        out.append("  ".join(str(c).ljust(w) for c, w in zip(columns, widths)))
        out.extend("  ".join(str(v).ljust(w) for v, w in zip(r, widths)) for r in rows)
        if not rows:
            out.append("(no rows)")
        out.append("")
    return "\n".join(out)


def _table(columns, rows):
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{html.escape('' if v is None else str(v))}</td>" for v in r) + "</tr>"
                   for r in rows) or f'<tr><td colspan="{len(columns)}">No rows yet</td></tr>'
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def dashboard_html(conn, now=None):
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sections = []
    for title, filename in REPORTS:
        sections.append(f"<h2>{html.escape(title)}</h2>{_table(*run_query(conn, filename))}")

    leads = conn.execute(
        """SELECT l.event_id, a.company_name, l.score, l.band, COALESCE(l.owner, l.team) AS rep, l.score_reasons
           FROM leads l JOIN accounts a ON a.domain = l.domain ORDER BY l.score DESC, l.event_id"""
    ).fetchall()
    sections.append("<h2>Leads</h2>" + _table(
        ["event", "company", "score", "band", "rep or queue", "why (computed in code)"],
        [(r["event_id"], r["company_name"], r["score"], r["band"], r["rep"],
          "; ".join(json.loads(r["score_reasons"] or "[]"))) for r in leads]))

    drafts = conn.execute(
        """SELECT p.id, a.company_name, l.owner, p.status, p.decided_by, p.reason, p.draft
           FROM approvals p JOIN leads l ON l.id = p.lead_id JOIN accounts a ON a.domain = l.domain
           ORDER BY p.id"""
    ).fetchall()
    cards = "".join(
        f'<div class="draft"><b>#{d["id"]} {html.escape(d["company_name"])}</b> · rep {html.escape(d["owner"] or "")} · '
        f'<span class="s-{d["status"]}">{d["status"]}</span>'
        + (f' by {html.escape(d["decided_by"])}' if d["decided_by"] else "")
        + (f' · reason: {html.escape(d["reason"])}' if d["reason"] else "")
        + f'<pre>{html.escape(d["draft"])}</pre></div>'
        for d in drafts) or "<p>No drafts yet.</p>"
    sections.append(f"<h2>Drafts and approvals</h2>{cards}")

    runs = conn.execute(
        "SELECT ran_at, step, status, detail FROM runs_log WHERE step NOT LIKE 'claude call %' ORDER BY id DESC LIMIT 25"
    ).fetchall()
    sections.append("<h2>Recent run log</h2>" + _table(["ran at", "step", "status", "detail"],
                                                       [tuple(r) for r in runs]))

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lead Router dashboard</title>
<style>
body{{font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;max-width:980px;margin:32px auto;padding:0 16px;color:#1d2433}}
h1{{margin-bottom:4px}} .sub{{color:#5b6475;margin-top:0}}
table{{border-collapse:collapse;width:100%;margin:8px 0 24px;font-size:14px}}
th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #e3e6ec;vertical-align:top}}
th{{background:#f5f7fa}} pre{{white-space:pre-wrap;background:#f5f7fa;padding:10px;border-radius:6px;font-size:13px}}
.draft{{margin-bottom:16px}} .s-pending{{color:#a15c00}} .s-sent{{color:#16794a}} .s-rejected{{color:#b42318}} .s-approved{{color:#1f5fbf}}
</style></head><body>
<h1>Lead Router</h1>
<p class="sub">Juniper Labs (fictional) inbound demo requests: scored, routed and drafted. Updated {html.escape(now)}.
Scores, routing and every number here are computed in code and SQL; Claude only writes the draft emails,
and nothing is sent until a rep approves it. Partner deal registrations follow fixed rules in code:
first registration wins for 90 days, conflicts go to the partner manager, and direct requests already in pipeline get no partner credit. Sample events are dated Nov 30, 2026, so speed-to-lead counts
from then to when the Process leads button ran.</p>
{''.join(sections)}
</body></html>
"""
