-- Lead Router (SQLite). Dates are ISO text; all scoring, routing and time math happens in code.
CREATE TABLE IF NOT EXISTS accounts (
  domain            TEXT PRIMARY KEY,          -- normalized: lowercase, no scheme, no www
  company_name      TEXT NOT NULL,
  website           TEXT,                      -- as returned by Clay; may not match domain
  employee_count    INTEGER,
  industry          TEXT,
  country           TEXT,
  needs_review      TEXT,                      -- set by code, e.g. "Clay website figma.bot doesn't match figma.com"
  source            TEXT NOT NULL DEFAULT 'clay_export'
);

CREATE TABLE IF NOT EXISTS leads (
  id             INTEGER PRIMARY KEY,
  event_id       TEXT NOT NULL UNIQUE,          -- re-running an event never creates a second lead
  domain         TEXT NOT NULL REFERENCES accounts(domain),
  requester_role TEXT,
  message        TEXT,
  requested_at   TEXT NOT NULL,
  score          INTEGER,
  score_reasons  TEXT,                          -- JSON list of reasons, written by code
  band           TEXT CHECK (band IN ('hot', 'warm', 'nurture')),
  team           TEXT,
  owner          TEXT,
  routed_at      TEXT,
  salesforce_id  TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
  id          INTEGER PRIMARY KEY,
  lead_id     INTEGER NOT NULL REFERENCES leads(id),
  kind        TEXT NOT NULL DEFAULT 'first_touch_email',
  draft       TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'sent')),
  decided_by  TEXT,
  decided_at  TEXT,
  reason      TEXT,
  created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs_log (
  id      INTEGER PRIMARY KEY,
  ran_at  TEXT NOT NULL,
  step    TEXT NOT NULL,
  status  TEXT NOT NULL CHECK (status IN ('ok', 'skipped', 'failed')),
  detail  TEXT,
  alerted INTEGER NOT NULL DEFAULT 0
);

-- The approval gate, backed by the database itself (not only by Python):
-- a draft can only become 'sent' from 'approved', and can't be created already 'sent'.
CREATE TRIGGER IF NOT EXISTS approvals_only_approved_can_be_sent
BEFORE UPDATE OF status ON approvals
WHEN NEW.status = 'sent' AND OLD.status IS NOT 'approved'
BEGIN
  SELECT RAISE(ABORT, 'only an approved draft can be sent');
END;

CREATE TRIGGER IF NOT EXISTS approvals_cannot_start_sent
BEFORE INSERT ON approvals
WHEN NEW.status IN ('sent', 'approved')
BEGIN
  SELECT RAISE(ABORT, 'a new draft must start as pending');
END;

-- A rejected draft stays rejected. (A sent draft may only drop back to 'approved',
-- which code does when Slack delivery fails, so a person can retry the send.)
CREATE TRIGGER IF NOT EXISTS approvals_rejected_is_final
BEFORE UPDATE OF status ON approvals
WHEN OLD.status = 'rejected' AND NEW.status IS NOT 'rejected'
BEGIN
  SELECT RAISE(ABORT, 'a rejected draft cannot change status');
END;

CREATE TRIGGER IF NOT EXISTS approvals_sent_only_back_to_approved
BEFORE UPDATE OF status ON approvals
WHEN OLD.status = 'sent' AND NEW.status NOT IN ('sent', 'approved')
BEGIN
  SELECT RAISE(ABORT, 'a sent draft cannot change status');
END;
