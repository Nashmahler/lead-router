"""Score a lead against the ICP rules. Pure code: no model, no I/O."""
import re


def _matches(rule, value):
    if value is None or value == "":
        return False
    if "between" in rule:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return False
        low, high = rule["between"]
        return low <= number <= high
    if "in" in rule:
        return str(value).strip().lower() in {str(v).strip().lower() for v in rule["in"]}
    if "contains_any" in rule:
        # Whole-word match, so "ops" doesn't fire inside "Hops" or "Workshops".
        words = set(re.findall(r"[a-z0-9]+", str(value).lower()))
        return any(str(k).lower() in words for k in rule["contains_any"])
    return False


def band_for(score, icp):
    bands = icp["bands"]
    if score >= bands["hot"]:
        return "hot"
    if score >= bands["warm"]:
        return "warm"
    return "nurture"


def score_lead(fields, icp):
    """fields: dict keyed by the names used in icp.yaml ("Employee Count", requester_role, ...).

    Returns (score, reasons, band). Each reason looks like "+35 employee count in ...".
    A missing field simply earns nothing.
    """
    score = 0
    reasons = []
    for rule in icp["rules"]:
        if _matches(rule, fields.get(rule["field"])):
            score += rule["points"]
            reasons.append(f"+{rule['points']} {rule['reason']}")
    return score, reasons, band_for(score, icp)
