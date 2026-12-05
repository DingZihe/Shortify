import json
import urllib.error

import pytest

from shortify.select import llm


class FakeResponse:
    def __init__(self, text):
        self._text = text

    def read(self):
        return self._text.encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _serve(monkeypatch, payload, seen=None):
    def urlopen(request, timeout=None):
        if seen is not None:
            seen.append(json.loads(request.data.decode()))
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return FakeResponse(text)

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)


def test_picks_are_parsed_sorted_and_clamped(monkeypatch):
    _serve(monkeypatch, {"picks": [
        {"index": 2, "title": "  the second one  ", "score": 120},
        {"index": 1, "title": "the first one", "score": 40},
        {"index": 9, "title": "invented", "score": 99},
        {"index": 2, "title": "duplicate", "score": 10},
        {"index": "x", "title": "nonsense", "score": 10},
    ]})
    picks = llm.rerank(["first words", "second words"], base_url="http://m/v1", model="m")
    assert [(p.index, p.title, p.score) for p in picks] == [
        (2, "the second one", 100.0),
        (1, "the first one", 40.0),
    ]


def test_a_fenced_answer_is_accepted(monkeypatch):
    _serve(monkeypatch, '```json\n{"picks":[{"index":1,"title":"ok","score":5}]}\n```')
    assert llm.rerank(["words"], base_url="http://m/v1", model="m")[0].title == "ok"


def test_json_mode_is_requested_first(monkeypatch):
    seen = []
    _serve(monkeypatch, {"picks": [{"index": 1, "title": "t", "score": 1}]}, seen)
    llm.rerank(["words"], base_url="http://m/v1", model="m")
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["model"] == "m"


def test_a_server_without_json_mode_is_asked_again(monkeypatch):
    bodies = []
    answers = [urllib.error.HTTPError("http://m", 400, "Bad Request", {}, None)]

    def urlopen(request, timeout=None):
        bodies.append(json.loads(request.data.decode()))
        if answers:
            raise answers.pop()
        return FakeResponse('{"picks":[{"index":1,"title":"second try","score":3}]}')

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    picks = llm.rerank(["words"], base_url="http://m/v1", model="m")
    assert picks[0].title == "second try"
    assert "response_format" not in bodies[1]


def test_an_unreachable_endpoint_raises(monkeypatch):
    def urlopen(request, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    with pytest.raises(llm.LlmError):
        llm.rerank(["words"], base_url="http://m/v1", model="m")


def test_garbage_and_empty_answers_raise(monkeypatch):
    _serve(monkeypatch, "sure, here are some ideas: 1, 2, 3")
    with pytest.raises(llm.LlmError):
        llm.rerank(["words"], base_url="http://m/v1", model="m")

    _serve(monkeypatch, {"picks": [{"index": 4, "title": "nope"}]})
    with pytest.raises(llm.LlmError):
        llm.rerank(["words"], base_url="http://m/v1", model="m")


def test_nothing_to_rank_costs_nothing(monkeypatch):
    def urlopen(request, timeout=None):
        raise AssertionError("the endpoint should not be called")

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    assert llm.rerank([], base_url="http://m/v1", model="m") == []
    assert llm.rerank(["   "], base_url="http://m/v1", model="m") == []
