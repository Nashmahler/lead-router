import pytest

from lead_router.config import load_icp
from lead_router.scoring import score_lead

ICP = load_icp()


def fields(emp, industry, country, role):
    return {"Employee Count": emp, "Industry": industry, "Country": country, "requester_role": role}


def test_sweet_spot_hot_lead_adds_up_and_saves_reasons():
    score, reasons, band = score_lead(
        fields(401, "Software Development", "US", "Business Operations Manager"), ICP)
    assert score == 85 and band == "hot"
    assert reasons == [
        "+35 employee count in our sweet spot (100-2,000)",
        "+25 target industry",
        "+10 region we sell into",
        "+15 requester is in a buying function",
    ]


def test_large_company_gets_20_not_35():
    score, reasons, band = score_lead(
        fields(9419, "Software Development", "US", "Head of Revenue Operations"), ICP)
    assert score == 70 and band == "warm"
    assert "+20 large company (2,000+)" in reasons
    assert not any(r.startswith("+35") for r in reasons)


def test_figma_is_nurture_wrong_industry():
    score, _, band = score_lead(fields(3069, "Design Services", "US", "VP Finance"), ICP)
    assert (score, band) == (45, "nurture")


def test_engineer_role_earns_no_role_points():
    score, _, band = score_lead(fields(206, "Software Development", "US", "Software Engineer"), ICP)
    assert (score, band) == (70, "warm")


@pytest.mark.parametrize("emp,expected", [(99, 0), (100, 35), (2000, 35), (2001, 20), (None, 0)])
def test_employee_boundaries(emp, expected):
    score, _, _ = score_lead(fields(emp, None, None, None), ICP)
    assert score == expected


def test_role_matches_whole_words_only():
    assert score_lead(fields(None, None, None, "Workshops Lead"), ICP)[0] == 0
    assert score_lead(fields(None, None, None, "RevOps Director"), ICP)[0] == 15


def test_band_thresholds():
    # 75 -> hot, 50 -> warm, 49 -> nurture, using a tiny custom ICP
    icp = {"rules": [{"field": "x", "between": [0, 100], "points": 75, "reason": "r"}],
           "bands": {"hot": 75, "warm": 50}}
    assert score_lead({"x": 1}, icp)[2] == "hot"
    icp["rules"][0]["points"] = 50
    assert score_lead({"x": 1}, icp)[2] == "warm"
    icp["rules"][0]["points"] = 49
    assert score_lead({"x": 1}, icp)[2] == "nurture"


def test_all_missing_fields_scores_zero():
    assert score_lead({}, ICP) == (0, [], "nurture")
