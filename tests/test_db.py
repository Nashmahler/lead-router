from lead_router.db import assigned_counts, connect, get_account, load_accounts


def test_loads_all_15_accounts_and_is_repeatable():
    conn = connect(":memory:")
    assert load_accounts(conn) == 15
    load_accounts(conn)
    assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 15


def test_mismatches_are_flagged_and_clean_rows_are_not():
    conn = connect(":memory:")
    load_accounts(conn)
    assert get_account(conn, "figma.com")["needs_review"] == "Clay website figma.bot doesn't match figma.com"
    assert "notion.com" in get_account(conn, "notion.so")["needs_review"]
    flagged = [r["domain"] for r in conn.execute("SELECT domain FROM accounts WHERE needs_review IS NOT NULL")]
    assert sorted(flagged) == ["figma.com", "notion.so"]


def test_fields_are_typed():
    conn = connect(":memory:")
    load_accounts(conn)
    a = get_account(conn, "personio.com")
    assert (a["employee_count"], a["country"], a["company_name"]) == (2165, "DE", "Personio")


def test_assigned_counts_empty_at_start():
    assert assigned_counts(connect(":memory:")) == {}
