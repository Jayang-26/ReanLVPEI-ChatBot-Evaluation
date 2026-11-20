import modules.questionnaire as Q


def test_codes_unique_and_indexed():
    codes = [it[0] for s in Q.SECTIONS.values() for it in s["items"]] + [c for c, _ in Q.RSVP_ITEMS]
    assert len(codes) == len(set(codes))
    assert all(c in Q.ITEM_INDEX for c in codes)


def test_rsvp_overall():
    ok = {c: "Asked once" for c, _ in Q.RSVP_ITEMS[:4]}
    assert Q.rsvp_overall(ok) == "Yes"
    assert Q.rsvp_overall({**ok, "RSVP4": "Asked again"}) == "Partly"
    assert Q.rsvp_overall({**ok, "RSVP2": "Missing"}) == "No"
    assert Q.rsvp_overall({"RSVP1": "Asked once"}) is None
