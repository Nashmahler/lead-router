from lead_router import report
from lead_router.__main__ import main

from .helpers import processed_db


def test_report_numbers_come_from_sql():
    conn = processed_db()
    _, rows = report.run_query(conn, "nurture_rate.sql")
    assert rows == [(6, 1, 16.7)]
    _, rows = report.run_query(conn, "speed_to_lead.sql")
    hot = next(r for r in rows if r[0] == "hot")
    assert hot[1] == 2 and hot[2] > 0
    _, rows = report.run_query(conn, "leads_by_band_and_rep.sql")
    assert ("nurture", "Nurture", 1) in rows


def test_dashboard_has_no_emails_or_secrets():
    page = report.dashboard_html(processed_db(), now="test")
    assert "@" not in page and "hooks.slack.com" not in page and "<h2>Leads</h2>" in page


def test_cli_end_to_end(tmp_path, capsys):
    db = str(tmp_path / "t.db")
    assert main(["process", "--db", db]) == 0  # the two planted bad events are logged and alerted
    assert main(["send", "1", "--db", db]) == 1  # not approved yet: refused
    assert main(["approve", "1", "--by", "Avery Stone", "--send", "--db", db]) == 0
    assert main(["reject", "2", "--by", "Lena", "--reason", "too generic", "--db", db]) == 0
    assert main(["approve", "2", "--by", "Avery Stone", "--db", db]) == 1  # rejected is final
    assert main(["dashboard", "--db", db, "--out", str(tmp_path / "index.html")]) == 0
    assert main(["--db", db]) == 0  # no command means process; a rerun changes nothing
    out = capsys.readouterr().out
    assert "new=0 already_processed=6" in out and "drafted=0" in out
