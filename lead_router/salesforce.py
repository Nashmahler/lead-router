"""Push scored and routed leads to Salesforce as upserts by external ID (Event_Id__c).

Nothing here decides a score or an owner: it only copies what SQLite already holds.
"""
import json

# Reps are fictional, so they are not Salesforce users. OwnerId stays with the Run As user,
# and the routing result is recorded in Routed_Team__c / Routed_Rep__c.
EXTERNAL_ID_FIELD = "Event_Id__c"


def build_payload(lead, account):
    """Build the Salesforce Lead body for one lead row and its account row.

    No real person's name, email or phone is sent. LastName is a placeholder built from the
    event id (Salesforce requires one) and the external ID itself goes in the URL, not the body.
    """
    reasons = json.loads(lead["score_reasons"]) if lead["score_reasons"] else []
    return {
        "LastName": f"Requester {lead['event_id']}",
        "Company": account["company_name"],
        "Title": lead["requester_role"],
        "LeadSource": "Web",
        "NumberOfEmployees": account["employee_count"],
        "Website": lead["domain"],
        "Description": lead["message"],
        "Lead_Score__c": lead["score"],
        "Score_Reasons__c": "\n".join(reasons),
        "Lead_Band__c": lead["band"],
        "Routed_Team__c": lead["team"],
        "Routed_Rep__c": lead["owner"],
        "Routed_At__c": lead["routed_at"],
        "Needs_Review__c": account["needs_review"],
    }


def unsynced_leads(conn):
    """Leads not yet pushed, oldest request first. Returns [(lead_row, account_row), ...].

    salesforce_id IS NULL only saves calls. The external ID is what prevents duplicates.
    """
    leads = conn.execute(
        "SELECT * FROM leads WHERE salesforce_id IS NULL ORDER BY requested_at, id"
    ).fetchall()
    out = []
    for lead in leads:
        account = conn.execute("SELECT * FROM accounts WHERE domain = ?", (lead["domain"],)).fetchone()
        out.append((lead, account))
    return out
