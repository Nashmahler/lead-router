import pytest

from lead_router.config import load_routing
from lead_router.routing import pick_rep, route, segment_for, team_for

R = load_routing()


@pytest.mark.parametrize("emp,seg", [(1, "SMB"), (199, "SMB"), (200, "Mid-Market"),
                                     (1999, "Mid-Market"), (2000, "Enterprise"), (30463, "Enterprise"),
                                     (None, None)])
def test_segments(emp, seg):
    assert segment_for(emp, R) == seg


@pytest.mark.parametrize("country,emp,team", [
    ("US", 401, "NA-Mid-Market"), ("CA", 30463, "NA-Enterprise"), ("de", 2165, "EMEA-Enterprise"),
    ("US", 50, "NA-SMB"), ("JP", 500, None), (None, 500, None), ("US", None, None),
])
def test_team_for(country, emp, team):
    assert team_for(country, emp, R) == team


def test_fewest_leads_wins_and_ties_go_alphabetical():
    assert pick_rep("NA-Mid-Market", R, {}) == "Casey Nguyen"
    assert pick_rep("NA-Mid-Market", R, {"Casey Nguyen": 1}) == "Riley Park"
    assert pick_rep("NA-Mid-Market", R, {"Casey Nguyen": 2, "Riley Park": 2}) == "Casey Nguyen"


def test_round_robin_is_fair_over_many_leads():
    counts = {}
    for _ in range(10):
        _, owner = route("warm", "US", 500, R, counts)
        counts[owner] = counts.get(owner, 0) + 1
    assert counts == {"Casey Nguyen": 5, "Riley Park": 5}


def test_counts_for_other_teams_dont_matter():
    # Avery is NA-SMB; her count must not affect NA-Mid-Market picks
    assert pick_rep("NA-Mid-Market", R, {"Avery Stone": 99}) == "Casey Nguyen"


def test_single_rep_team():
    assert route("hot", "CA", 30463, R, {}) == ("NA-Enterprise", "Morgan Reyes")


def test_nurture_band_has_no_owner_even_if_team_exists():
    assert route("nurture", "US", 3069, R, {}) == ("Nurture", None)


@pytest.mark.parametrize("country,emp", [("JP", 500), (None, 500), ("US", None)])
def test_unroutable_goes_to_nurture(country, emp):
    assert route("hot", country, emp, R, {}) == ("Nurture", None)
