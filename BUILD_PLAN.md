# Build plan: Lead Router (~6 hours)

**The problem:** inbound demo requests sit in a queue. Someone looks up each company by hand, guesses whether it's a good fit, picks a rep, and writes a first email. Good leads wait hours; bad leads waste rep time.

**What it does:** when a demo request comes in, it joins the company's enrichment data (exported from Clay), scores the fit against an ideal customer profile, routes it to the right rep in Salesforce, and drafts a first-touch email that the rep approves before anything is sent. Slack gets the alerts, and a report shows speed-to-lead and where leads went.

**The rules:** scores and routing are computed in code; a rep approves anything sent to a prospect; Salesforce writes never duplicate; every run is logged; failures alert once.

## Before Session 1 (Nash, ~20 min)
- [x] In a free Clay workspace, imported `data/clay_input.csv` (15 company domains), ran Clay's "Enrich company" (name, website, employee count, industry, country) and exported `data/clay_export.csv`. Company-level data only: no people. Clay's free enrichment returned no funding data, so the scoring rules were adjusted to the fields it did return.

## Session 1 (~1.5h): data in, scored and routed (no outside services)
- [x] Read `data/sample_events/` (fake "demo requested" webhooks) and join each to `data/clay_export.csv` by domain (normalize the domain first)
- [x] Score each lead against `data/icp.yaml` in Python, saving the score and the reasons ("+30 employee count in range")
- [x] Route with `data/routing.yaml`: by region and segment, round-robin within a team; unknown or low-score leads go to a nurture queue
- [x] Save leads, scores and assignments in SQLite (`schema.sql`); running the same event twice changes nothing
- [x] A lead whose domain isn't in the Clay export is logged and skipped with a clear error, not guessed
- [x] Enrichment check: compare Clay's Website domain with the requested domain and set `needs_review` when they differ (Clay returned figma.bot for figma.com). Flag it, don't block it: some mismatches are real (notion.so now redirects to notion.com), so a person decides
- [x] Tests: scoring math, routing rules, round-robin fairness, idempotency, missing enrichment

## Session 2 (~1.5h): Salesforce
- [x] Create or update a Lead in the Salesforce Developer Edition org via the REST API, with the owner from routing and the score in a custom field (confirmed live: 6 leads created)
- [x] Idempotent: use an external ID (the event id) so a re-run updates instead of duplicating (confirmed live: re-sync after resetting local marks gave 6 updated, 0 created, still 6 leads)
- [x] Without Salesforce credentials, print what would be written (dry run), so tests never touch Salesforce
- [x] Tests: dry-run payloads, upsert by external ID, a Salesforce error is logged and alerted (alerts go to stderr until Slack in Session 3)

## Session 3 (~1.5h): the AI draft, with approval, and Slack
- [x] One Claude call drafts a short first-touch email from the company facts and the request; saved as `pending` in `approvals`
- [x] Approve / reject commands (and GitHub buttons later); only approved drafts can be "sent" (posted to Slack, never real email); a database trigger backs this up
- [x] Slack: new hot lead alert to the assigned rep, pending draft, sent draft, failure alerts (once per failure)
- [x] Tests: an unapproved draft can never be sent; cut-off reply is a failure; the 2-call cap

## Session 4 (~1.5h): buttons, report, ship it
- [x] GitHub Actions buttons: Process leads, Approve, Reject, Pipeline report (database committed by github-actions[bot])
- [x] Pipeline report in SQL: leads by score band and rep, speed-to-lead (request to routed, in minutes), nurture rate
- [x] Static dashboard page (GitHub Pages), no emails or secrets
- [x] README with a diagram, the rules and where each is enforced, known gaps, and what broke

## Session 5 (~2h): partner deal registration
- [x] Partner registrations as a second event feed (`data/partner_events/`), partners in `data/partners.yaml`
- [x] Rules in code: first registration wins for 90 days, second claim becomes a conflict, a recent direct request means already in pipeline, accepted deals are scored and routed like any lead
- [x] Direct requests during a registration are credited to the partner (SQL view); partner-registered leads get no cold-email draft
- [x] Slack message to the partner manager, once per registration or credited lead
- [x] SQL: partner pipeline and registrations, added to the dashboard
- [x] Tests: first wins, exact 90-day expiry, conflict, already in pipeline, credit, idempotency, bad registrations, no draft, one Slack message each

## Known gaps
- Clay's free plan can't be called from code, so enrichment is a CSV export. On a paid plan, Clay's CRM sync or HTTP API would replace that step.
- More gaps are listed in the README.
