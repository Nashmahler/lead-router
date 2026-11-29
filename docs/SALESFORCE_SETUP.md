# Salesforce setup (Developer Edition)

Juniper Labs and every requester are fictional. Credentials go in a local `.env` (gitignored) or the cloud environment's variables, never in git or chat. Screen labels change between Salesforce releases; `python -m lead_router.salesforce --check` tells you what is still missing.

## 1. Custom fields on Lead
Setup > Object Manager > Lead > Fields & Relationships > New. On each field make it visible to the Run As user's profile (field-level security), or the API reports "No such column".

| Label | API name | Type | Notes |
|---|---|---|---|
| Event Id | `Event_Id__c` | Text(40) | tick **External ID** and **Unique** |
| Lead Score | `Lead_Score__c` | Number(3,0) | |
| Score Reasons | `Score_Reasons__c` | Long Text Area(5000) | |
| Lead Band | `Lead_Band__c` | Text(20) | |
| Routed Team | `Routed_Team__c` | Text(40) | |
| Routed Rep | `Routed_Rep__c` | Text(80) | |
| Routed At | `Routed_At__c` | Date/Time | |
| Needs Review | `Needs_Review__c` | Text(255) | Clay website mismatch flag |

## 2. Integration user
The client credentials flow runs as one fixed user. Create a dedicated user (Setup > Users > New User) with the Salesforce Integration license and an API-only profile if the org has them, otherwise System Administrator.

## 3. External Client App
1. Setup > External Client App Manager > New External Client App (`Lead Router`).
2. Enable OAuth. The callback URL is required but unused by this flow: `https://login.salesforce.com/services/oauth2/success`. Scope: **Manage user data via APIs (api)**.
3. Flow Enablement: **Enable Client Credentials Flow**.
4. Policies tab > Edit: enable the client credentials flow and set **Run As** to the integration user. Save.
5. Settings tab > OAuth Settings > Consumer Key and Secret (Salesforce emails a verification code).

## 4. Local settings
Copy `.env.example` to `.env` and fill in `SALESFORCE_INSTANCE_URL` (Setup > My Domain, ends in `.my.salesforce.com`, not `login.salesforce.com`), `SALESFORCE_CLIENT_ID` (Consumer Key) and `SALESFORCE_CLIENT_SECRET` (Consumer Secret).

```bash
python -m lead_router.salesforce --check     # token, API version, fields; prints OK/FAIL only, never secrets
python -m lead_router.salesforce --dry-run   # print payloads, send nothing
python -m lead_router.salesforce             # upsert unsynced leads (dry run if credentials are missing)
```

## What is sent
`PATCH .../sobjects/Lead/Event_Id__c/<event id>`: Salesforce creates the lead if the id is new and updates it if it exists, so a re-run never duplicates. `LastName` is the placeholder `Requester <event id>`; no real name, email or phone is sent.

## Known gaps
- The routed rep is recorded in `Routed_Rep__c` and `Routed_Team__c` because the reps are fictional and are not Salesforce users. `OwnerId` stays with the integration user. With real reps, add a rep-to-user-ID mapping to `routing.yaml` and set `OwnerId` from it.
- The integration user's profile is broader than least privilege.
- A failure that repeats exactly after the lead synced in between is not alerted again (failures are deduplicated by step and message).
- Alerts print to stderr until Slack arrives in Session 3.
