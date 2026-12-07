import pytest

from shortify.select import revisions

BOUNDS = dict(total=100.0, min_seconds=15.0, max_seconds=60.0, candidates=[(10.0, 40.0)])


def _revision(start, end, title="a moment", reason="because"):
    return {"start": start, "end": end, "title": title, "reason": reason}


def test_a_valid_revision_is_accepted():
    accepted = revisions.validate({"revisions": [_revision(12, 45)]}, **BOUNDS)
    assert len(accepted) == 1
    assert (accepted[0].start, accepted[0].end) == (12.0, 45.0)
    assert accepted[0].duration == 33.0


def test_out_of_bounds_revisions_are_dropped():
    payload = {"revisions": [
        _revision(90, 120),   # past the source
        _revision(-5, 20),    # before it
        _revision(30, 30),    # no length at all
        _revision(0, 8),      # under the band
        _revision(0, 90),     # over the band
    ]}
    assert revisions.validate(payload, **BOUNDS) == []


def test_a_revision_far_from_the_candidates_is_dropped():
    payload = {"revisions": [_revision(60, 80)]}
    assert revisions.validate(payload, **BOUNDS) == []


def test_a_revision_that_moves_a_boundary_is_kept():
    moved = revisions.validate({"revisions": [_revision(2, 50)]}, **BOUNDS)
    assert len(moved) == 1


def test_duplicates_and_empty_titles_are_dropped():
    payload = {"revisions": [
        _revision(12, 45, title="kept"),
        _revision(12, 45, title="same seconds"),
        _revision(20, 50, title="   "),
    ]}
    accepted = revisions.validate(payload, **BOUNDS)
    assert [revision.title for revision in accepted] == ["kept"]


def test_no_more_revisions_than_candidates():
    payload = {"revisions": [
        _revision(12, 45, title="one"),
        _revision(2, 50, title="two"),
        _revision(5, 55, title="three"),
    ]}
    assert len(revisions.validate(payload, **BOUNDS)) == 1


def test_round_two_sees_the_neighbours_and_the_reason(monkeypatch):
    prompts = []
    answers = [
        {"insufficient": "the premise is just before the clip"},
        {"revisions": [_revision(5, 50, title="with the premise")]},
    ]

    def ask(prompt, **kwargs):
        prompts.append(prompt)
        return answers.pop(0)

    monkeypatch.setattr(revisions, "ask_json", ask)
    accepted = revisions.propose(
        topic="why the guest dropped microservices",
        context="the guest explains the decision",
        neighbours="before: we had three services",
        base_url="http://model/v1",
        model="m",
        **BOUNDS,
    )
    assert accepted[0].title == "with the premise"
    assert "we had three services" not in prompts[0]
    assert "we had three services" in prompts[1]
    assert "the premise is just before the clip" in prompts[1]
    assert "microservices" in prompts[0]


def test_two_insufficient_answers_end_with_a_reason(monkeypatch):
    asks = []

    def ask(prompt, **kwargs):
        asks.append(prompt)
        return {"insufficient": "nothing about pricing"}

    monkeypatch.setattr(revisions, "ask_json", ask)
    with pytest.raises(revisions.NoAnswer) as error:
        revisions.propose(
            topic="pricing", context="we talk about hiring",
            base_url="http://model/v1", model="m", **BOUNDS,
        )
    assert "pricing" in str(error.value)
    assert len(asks) == 2


def test_unusable_boundaries_are_not_retried_forever(monkeypatch):
    asks = []

    def ask(prompt, **kwargs):
        asks.append(prompt)
        return {"revisions": [_revision(0, 90)]}  # too long, every round

    monkeypatch.setattr(revisions, "ask_json", ask)
    with pytest.raises(revisions.NoAnswer):
        revisions.propose(
            topic="anything", context="text",
            base_url="http://model/v1", model="m", **BOUNDS,
        )
    assert len(asks) == 2


def test_no_topic_or_no_candidates_asks_nothing(monkeypatch):
    def ask(prompt, **kwargs):
        raise AssertionError("should not be called")

    monkeypatch.setattr(revisions, "ask_json", ask)
    with pytest.raises(revisions.NoAnswer):
        revisions.propose(
            topic="  ", context="text", base_url="http://m", model="m", **BOUNDS
        )
    with pytest.raises(revisions.NoAnswer):
        revisions.propose(
            topic="x", context="text", base_url="http://m", model="m",
            total=10.0, min_seconds=2.0, max_seconds=5.0, candidates=[],
        )
