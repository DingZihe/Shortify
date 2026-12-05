from shortify.select.scoring import score


def test_questions_and_second_person_raise_the_score():
    hook = score("Why does this happen to you? Here's the truth.", 8.0)
    flat = score("Then we reviewed the schedule for the next quarter.", 8.0)
    assert hook.value > flat.value
    assert "question x1" in hook.reasons


def test_filler_and_housekeeping_are_penalised():
    result = score("Um, you know, subscribe, smash, today's video, um.", 10.0)
    assert result.value < 30
    assert any(reason.startswith("filler") for reason in result.reasons)
    assert any(reason.startswith("housekeeping") for reason in result.reasons)


def test_sparse_speech_is_penalised():
    words = " ".join(["word"] * 40)
    dense = score(words, 12.0)
    sparse = score(words, 60.0)
    assert dense.value > sparse.value
    assert "sparse speech" in sparse.reasons


def test_the_cold_open_is_discounted():
    text = "This is how you fix the thing nobody tells you about."
    early = score(text, 30.0, position=0.02)
    middle = score(text, 30.0, position=0.5)
    assert early.value < middle.value
    assert "cold open" in early.reasons


def test_score_is_bounded():
    low = score("..", 0.1, position=0.0)
    high = score("why you never? you? why? how? " * 20, 40.0, position=0.9)
    assert 0 <= low.value <= 100
    assert 0 <= high.value <= 100
