"""Routing: region + segment -> team, then round-robin within the team. Pure code."""


def region_for(country, routing):
    if not country:
        return None
    for region, countries in routing["regions"].items():
        if str(country).strip().upper() in {c.upper() for c in countries}:
            return region
    return None


def segment_for(employee_count, routing):
    if employee_count is None:
        return None
    for seg in sorted(routing["segments"], key=lambda s: s["max_employees"]):
        if employee_count <= seg["max_employees"]:
            return seg["name"]
    return None


def team_for(country, employee_count, routing):
    """Returns a team name like 'NA-Mid-Market', or None if region/segment/team is unknown."""
    region = region_for(country, routing)
    segment = segment_for(employee_count, routing)
    if region is None or segment is None:
        return None
    team = f"{region}-{segment}"
    return team if routing["teams"].get(team) else None


def pick_rep(team, routing, assigned_counts):
    """Fewest leads assigned goes next; ties go alphabetically.

    assigned_counts: {rep name: leads already assigned}, read from the database.
    """
    reps = routing["teams"][team]
    return min(reps, key=lambda rep: (assigned_counts.get(rep, 0), rep))


def route(band, country, employee_count, routing, assigned_counts):
    """Returns (team, owner). Nurture band or unroutable leads go to the nurture queue with no owner."""
    nurture = (routing["nurture_queue"], None)
    if band == "nurture":
        return nurture
    team = team_for(country, employee_count, routing)
    if team is None:
        return nurture
    return team, pick_rep(team, routing, assigned_counts)
