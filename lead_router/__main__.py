"""Command line.

python -m lead_router process   score and route new events, draft first-touch emails, notify, alert failures
python -m lead_router partners  apply partner deal-registration rules, route accepted deals, tell the partner manager
python -m lead_router approve ID --by NAME [--send]
python -m lead_router reject ID --by NAME --reason TEXT
python -m lead_router send ID
python -m lead_router report
python -m lead_router dashboard [--out docs/index.html]

Every command takes --db PATH. Running with no command is the same as `process`.
Salesforce sync stays its own command: python -m lead_router.salesforce
"""
import argparse
import json
import sys

from . import approvals, partners, slack
from .alerts import alert_new_failures
from .db import DEFAULT_DB, connect, load_accounts
from .draft import _fail_once, draft_all
from .pipeline import run
from .report import dashboard_html, text_report
from .salesforce import load_env_file


def notify_hot_leads(conn, post=slack.post):
    """Tell the assigned rep about each new hot lead, once (a runs_log row marks it done)."""
    rows = conn.execute(
        """SELECT l.*, a.company_name FROM leads l JOIN accounts a ON a.domain = l.domain
           WHERE l.band = 'hot' AND l.owner IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM runs_log r WHERE r.step = 'notify hot ' || l.event_id AND r.status = 'ok')
           ORDER BY l.requested_at"""
    ).fetchall()
    for row in rows:
        lead = dict(row) | {"reasons": json.loads(row["score_reasons"] or "[]")}
        try:
            post(slack.hot_lead_message(lead, {"company_name": row["company_name"]}))
        except slack.SlackError as exc:
            _fail_once(conn, f"notify hot {row['event_id']}", str(exc))
            continue
        approvals.log_run(conn, f"notify hot {row['event_id']}", "ok", f"told {row['owner']}")
    return len(rows)


def cmd_process(conn, args):
    load_accounts(conn)
    result = run(conn, args.events)
    for line in result["lines"]:
        print(line)
    print(f"new={result['new']} already_processed={result['already_processed']} failed={result['failed']}")
    notify_hot_leads(conn)
    drafts = draft_all(conn)
    print(f"drafted={drafts['drafted']} draft_failed={drafts['failed']}")
    alerted = alert_new_failures(conn)
    print(f"failures alerted={alerted}")
    # The planted bad events are expected failures; they are logged and alerted, so exit 0.
    unalerted = conn.execute("SELECT COUNT(*) FROM runs_log WHERE status='failed' AND alerted=0").fetchone()[0]
    return 1 if unalerted else 0


def cmd_partners(conn, args):
    load_accounts(conn)
    result = partners.run(conn, args.events)
    for line in result["lines"]:
        print(line)
    print(f"new={result['new']} already_processed={result['already_processed']} failed={result['failed']}")
    notify_hot_leads(conn)
    print(f"partner messages posted={partners.notify_partner_updates(conn)}")
    drafts = draft_all(conn)  # direct requests in the partner feed still get a first-touch draft
    print(f"drafted={drafts['drafted']} draft_failed={drafts['failed']}")
    print(f"failures alerted={alert_new_failures(conn)}")
    unalerted = conn.execute("SELECT COUNT(*) FROM runs_log WHERE status='failed' AND alerted=0").fetchone()[0]
    return 1 if unalerted else 0


def cmd_approve(conn, args):
    approvals.approve(conn, args.id, args.by)
    print(f"approval {args.id} approved by {args.by.strip()}")
    if args.send:
        return cmd_send(conn, args)
    return 0


def cmd_send(conn, args):
    approvals.send_approved(conn, args.id)
    print(f"approval {args.id} sent (posted to Slack)")
    return 0


def cmd_reject(conn, args):
    approvals.reject(conn, args.id, args.by, args.reason)
    print(f"approval {args.id} rejected by {args.by.strip()}")
    return 0


def cmd_report(conn, args):
    print(text_report(conn))
    return 0


def cmd_dashboard(conn, args):
    from pathlib import Path

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dashboard_html(conn), encoding="utf-8")
    print(f"wrote {out}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m lead_router")
    sub = parser.add_subparsers(dest="command")

    def add(name, func, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--db", default=str(DEFAULT_DB))
        p.set_defaults(func=func)
        return p

    p = add("process", cmd_process, "score, route, draft, notify")
    p.add_argument("--events", default=None, help="folder of event JSON files")
    p = add("partners", cmd_partners, "apply partner deal-registration rules")
    p.add_argument("--events", default=None, help="folder of partner event JSON files")
    p = add("approve", cmd_approve, "approve a pending draft")
    p.add_argument("id", type=int)
    p.add_argument("--by", required=True)
    p.add_argument("--send", action="store_true", help="send it right after approving")
    p = add("send", cmd_send, "send an approved draft")
    p.add_argument("id", type=int)
    p = add("reject", cmd_reject, "reject a pending draft")
    p.add_argument("id", type=int)
    p.add_argument("--by", required=True)
    p.add_argument("--reason", required=True)
    add("report", cmd_report, "print the pipeline report")
    p = add("dashboard", cmd_dashboard, "write the static dashboard page")
    p.add_argument("--out", default="docs/index.html")
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-"):
        argv.insert(0, "process")
    args = build_parser().parse_args(argv)
    load_env_file()
    conn = connect(args.db)
    try:
        return args.func(conn, args)
    except approvals.ApprovalError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        alert_new_failures(conn)
        return 1
    except slack.SlackError as exc:
        print(f"failed: {exc}", file=sys.stderr)
        alert_new_failures(conn)
        return 1


if __name__ == "__main__":
    sys.exit(main())
