# Lead Router

Routes inbound demo requests the way a RevOps team would: enrich the company, score the fit, assign the right rep in Salesforce, and draft a first-touch email that a rep approves before anything is sent.

Juniper Labs and every requester here are fictional. Companies are real, but only public company-level data (size, industry, country) is used, enriched in Clay. No person's name, email or phone number is stored.

**Live dashboard:** https://nashmahler.github.io/lead-router/

## How it works

```mermaid
flowchart LR
    A[Demo request<br/>event JSON] --> B[Join to Clay<br/>company data]
    B --> C[Score vs ICP<br/>in Python]
    C --> D{Band}
    D -- hot / warm --> E[Route to rep<br/>region + size,<br/>round-robin]
    D -- nurture --> F[Nurture queue]
    E --> G[(SQLite)]
    F --> G
    G --> H[Salesforce Lead<br/>upsert by event id]
    E --> I[Claude drafts<br/>first-touch email]
    I --> J[Pending approval]
    J -- rep approves --> K[Sent<br/>posted to Slack]
    J -- rep rejects --> L[Rejected, with reason]
    G --> M[SQL report +<br/>dashboard]
```

1. **Process leads** reads the sample events, joins each to the Clay export by domain, scores it against `data/icp.yaml`, and routes it with `data/routing.yaml`. Hot leads ping the assigned rep in Slack.
2. Each hot or warm lead gets one Claude call that drafts a short first-touch email. It's saved as **pending** and posted to Slack with its approval id.
3. A rep clicks **Approve** (or **Reject** with a reason) in GitHub Actions. Only an approved draft can be sent. In this demo, "sent" means posted to Slack; no real email goes out.
4. Leads are upserted into a Salesforce Developer org, keyed on the event id.
5. **Pipeline report** runs the SQL in `queries/`, and every button rebuilds the dashboard.

## Partner deal registration

A lot of B2B pipeline comes through consulting partners and systems integrators, and the hard part is credit: who brought the deal, and what happens when two partners claim the same company. `python -m lead_router partners` (the **Partner registrations** step of Process leads) applies fixed rules in code:

```mermaid
flowchart LR
    R[Partner registers<br/>a company] --> V{Partner in<br/>the program?}
    V -- no --> X[Logged + alerted<br/>not guessed]
    V -- yes --> H{Another registration<br/>still in force?}
    H -- yes --> C[Conflict<br/>partner manager decides]
    H -- no --> D{Direct request in<br/>the last 90 days?}
    D -- yes --> P[Already in pipeline<br/>no credit]
    D -- no --> A[Accepted for 90 days<br/>scored + routed like any lead]
    A --> Q[Later direct requests<br/>credited to the partner]
```

| Rule | Where it's enforced |
|---|---|
| First registration wins, for 90 days | `partners.register()` checks for a registration in force at that moment; `data/partners.yaml` sets the window |
| A second claim is never silently dropped | Saved as `conflict` with the registration it collided with, and the partner manager gets a Slack message |
| A company already talking to us gets no partner credit | A direct demo request in the last 90 days makes the registration `already_in_pipeline` |
| Direct requests during a registration are credited to the partner | The `lead_partner_credit` view in `schema.sql` |
| The partner owns first contact | Partner-registered leads get no Claude cold-email draft (`draft.leads_needing_drafts`) |
| Running the same registration twice changes nothing | `partner_registrations.registration_id` is UNIQUE |

**36-second demo:** [docs/partner_demo.mp4](docs/partner_demo.mp4)

The sample feed (`data/partner_events/`) covers each case: an expired registration that frees a company for a new partner, a conflict, a deal already in pipeline, a direct request credited to a partner, and a partner who isn't in the program. The dashboard adds partner pipeline and registration tables. The partners are fictional.

## Run it

```
pip install -r requirements.txt
python -m lead_router process                 # score, route, draft, notify
python -m lead_router partners                # partner deal registrations
python -m lead_router approve 1 --by "Your Name" --send
python -m lead_router reject 2 --by "Your Name" --reason "too generic"
python -m lead_router report
python -m lead_router dashboard
python -m lead_router.salesforce --check      # test Salesforce credentials and fields
python -m pytest
```

It runs with no keys. Without `LEADROUTER_API_KEY`, drafts are labeled samples and Claude isn't called. Without `LEADROUTER_SLACK_WEBHOOK`, Slack messages print to the console. Without Salesforce credentials, the sync prints what it would write.

In GitHub, the same commands are buttons under **Actions**: Process leads, Approve, Reject, Pipeline report. Each one saves the demo database (`data/demo/lead_router_demo.db`) back to the repo as github-actions[bot].

## The rules, and where each is enforced

| Rule | Where it's enforced |
|---|---|
| Scores, routing and dates are computed in code, never by the model | `scoring.py`, `routing.py`, and SQL in `queries/`. Claude only gets the facts and writes the email text |
| Nothing is sent to a prospect without a rep's approval | `approvals.send_approved()` flips `approved` to `sent` in one SQL statement before anything is posted. Database triggers in `schema.sql` block marking any other status as sent, block inserting a draft as approved or sent, and keep rejected drafts rejected |
| At most 2 Claude calls per lead | `draft._reserve_call()` counts and reserves the call in one INSERT. A failed call keeps its slot, so retries can't run away |
| A reply cut off at max_tokens is a failure | `draft.ask_claude()` checks `stop_reason` and saves nothing |
| Salesforce writes never duplicate | Upsert by external ID (`Event_Id__c`) in `salesforce.py` |
| Running the same event twice changes nothing | `leads.event_id` is UNIQUE and seen events are skipped |
| Every run is logged | `runs_log`: one row per step, failure and run summary |
| A failure alerts once | `alerts.alert_new_failures()` alerts each failed row once and marks it `alerted`. If Slack is down, the next run tries again |
| No real people's data | Requester emails are never read or stored. The Claude prompt and the dashboard have company facts and roles only |
| No secrets in code or logs | Keys come from env vars or GitHub secrets. Errors log only the exception type, never the webhook URL or token |

## What broke

- **A repeat Salesforce upsert came back as an error.** The docs led me to expect 204 for an update, but the live org answered 200. The code now treats 201 as created and 200 or 204 as updated.
- **My idempotency test proved nothing at first.** The second sync skipped leads already marked as synced, so it never hit Salesforce. I reset the local sync marks and ran it again: 6 updated, 0 created, still 6 leads.
- **Custom fields not found.** Two fields had been created as `Event__c` and `Lead__c`, not the names the code writes. `--check` caught it before any lead was sent. I renamed them to `Event_Id__c` and `Lead_Score__c` and made the score field visible.
- **Partner registrations jumped the queue.** Events were sorted by `requested_at`, which registrations don't have, so every registration ran before earlier demo requests and a deal already in pipeline was accepted. A test caught it; events now sort on one timeline.
- **Clay returned the wrong website for one company** (figma.bot for figma.com). Now a mismatch sets `needs_review` instead of silently trusting either domain.

## Known gaps

- Clay's free plan can't be called from code, so enrichment is a CSV export. On a paid plan, Clay's CRM sync or HTTP API would replace that step.
- "Sending" posts to Slack. A real version would send through the rep's mailbox (Gmail or Outlook) after approval.
- The reps are fictional, so the routed rep goes in a custom field (`Routed_Rep__c`) instead of the Lead's real Owner.
- A rejected draft isn't redrafted automatically. A rep would write their own or a new run would need a "redraft" button, still capped at 2 calls per lead.
- The sample events are dated Nov 30, 2026, so speed-to-lead counts from then to whenever Process leads ran. With live webhooks it would be seconds.
- Partner registrations come from a JSON feed. A real program would take them from a partner portal or a PRM tool, and a partner manager would resolve conflicts with a button instead of by hand.
- Event times are compared as UTC text, so every feed has to send `...Z` timestamps. Registrations are normalized in code; demo requests are assumed to already be in that format.
- Approve and Reject are GitHub buttons. A real team would use Slack buttons, which need a hosted endpoint.

See [BUILD_PLAN.md](BUILD_PLAN.md) for how it was built, and [docs/SALESFORCE_SETUP.md](docs/SALESFORCE_SETUP.md) for the Salesforce setup.
