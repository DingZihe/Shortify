import json

import pytest

from shortify import evaluate as harness
from shortify.select import llm as llm_module
from shortify.evaluate import (
    Model,
    Request,
    Source,
    blind,
    evaluate,
    load_manifest,
    main,
    rate_rows,
    run_one,
    summarize,
)
from shortify.select.types import Segment

SEGMENTS = (
    Segment(0.0, 30.0, "今天我们聊聊团队为什么放弃微服务架构"),
    Segment(60.0, 90.0, "你是否想过如何用三个步骤解决这个问题"),
)
SOURCE = Source(id="s1", duration=120.0, segments=SEGMENTS)
REQUEST = Request(source="s1", topic="微服务架构", min_seconds=15.0, max_seconds=60.0, limit=1)
MODEL = Model(base_url="http://model/v1", name="test-model")


def _manifest():
    return {
        "sources": [
            {
                "id": "s1",
                "duration": 120.0,
                "segments": [
                    {"start": segment.start, "end": segment.end, "text": segment.text}
                    for segment in SEGMENTS
                ],
            }
        ],
        "requests": [
            {"source": "s1", "topic": "微服务架构", "min_seconds": 15, "max_seconds": 60, "limit": 1}
        ],
    }


def _serve(monkeypatch, payload):
    calls = []

    def ask(prompt, **kwargs):
        calls.append(prompt)
        return payload

    monkeypatch.setattr(llm_module, "ask_json", ask)
    return calls


def test_the_manifest_parses():
    sources, requests = load_manifest(_manifest())
    assert [source.id for source in sources] == ["s1"]
    assert sources[0].duration == 120.0
    assert len(sources[0].segments) == 2
    assert requests[0].topic == "微服务架构"


def test_a_manifest_with_problems_says_which():
    with pytest.raises(ValueError):
        load_manifest({})
    broken = _manifest()
    broken["requests"][0]["source"] = "missing"
    with pytest.raises(ValueError, match="unknown source"):
        load_manifest(broken)
    broken = _manifest()
    broken["requests"][0]["max_seconds"] = 10
    with pytest.raises(ValueError, match="duration band"):
        load_manifest(broken)


def test_local_mode_ignores_the_topic_and_calls_no_model(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("local mode must not call a model")

    monkeypatch.setattr(harness, "rerank", forbidden)
    monkeypatch.setattr(harness.revision_step, "propose", forbidden)
    result = run_one("local", SOURCE, REQUEST, MODEL, window_seconds=30)
    assert result.calls == 0
    assert result.picks[0].start == 60.0  # the higher-scoring window, topic ignored
    assert result.picks[0].basis == "transcript"


def test_topic_mode_uses_one_call_and_takes_the_model_titles(monkeypatch):
    calls = _serve(monkeypatch, {"picks": [{"index": 1, "title": "模型起的标题", "score": 88}]})
    result = run_one("topic", SOURCE, REQUEST, MODEL, window_seconds=30)
    assert result.calls == 1
    assert len(calls) == 1
    assert result.picks[0].title == "模型起的标题"
    assert result.picks[0].basis == "model"
    assert "微服务架构" in calls[0]


def test_a_broken_model_keeps_the_local_pick(monkeypatch):
    def broken(prompt, **kwargs):
        raise llm_module.LlmError("down")

    monkeypatch.setattr(llm_module, "ask_json", broken)
    result = run_one("topic", SOURCE, REQUEST, MODEL, window_seconds=30)
    assert result.picks[0].basis == "transcript"
    assert "model failed" in result.note


def test_topic_mode_without_a_model_only_boosts(monkeypatch):
    monkeypatch.setattr(
        harness, "rerank", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model"))
    )
    result = run_one("topic", SOURCE, REQUEST, None, window_seconds=30)
    assert result.calls == 0
    assert result.picks[0].start == 0.0  # the topic pulled the matching window up
    assert "no model configured" in result.note


def test_revision_mode_accepts_a_proposal(monkeypatch):
    _serve(
        monkeypatch,
        {"revisions": [{"start": 5.0, "end": 58.0, "title": "带上前情", "reason": "因为前提在上一句"}]},
    )
    result = run_one("revise", SOURCE, REQUEST, MODEL, window_seconds=30)
    assert result.calls == 1
    assert result.picks[0].basis == "revision"
    assert (result.picks[0].start, result.picks[0].end) == (5.0, 58.0)


def test_an_insufficient_answer_is_recorded_not_hidden(monkeypatch):
    calls = _serve(monkeypatch, {"insufficient": "材料里没有讲定价"})
    result = run_one("revise", SOURCE, REQUEST, MODEL, window_seconds=30)
    assert result.picks == []
    assert result.calls == 2
    assert "no answer" in result.note
    assert "定价" in result.note
    assert len(calls) == 2


def test_the_blind_sheet_hides_modes_and_is_deterministic():
    results = [
        harness.Result("local", "s1", "t", [harness.Pick(0, 30, "a", 50, "transcript")]),
        harness.Result("topic", "s1", "t", [harness.Pick(0, 30, "b", 60, "model")]),
    ]
    rows, key = blind(results, seed=3)
    again, again_key = blind(results, seed=3)
    assert [row["item"] for row in rows] == [row["item"] for row in again]
    assert rows == again
    assert "mode" not in rows[0]
    assert sorted(key) == sorted(row["item"] for row in rows)
    assert sorted(entry["mode"] for entry in key.values()) == ["local", "topic"]
    assert key == again_key


def test_ratings_become_rates_per_mode():
    rows = [
        {"mode": "local", "theme_hit": 0, "standalone": 1, "accept": 0},
        {"mode": "local", "theme_hit": 0, "standalone": 1, "accept": 1},
        {"mode": "topic", "theme_hit": 1, "standalone": "", "accept": "1"},
        {"mode": "topic", "theme_hit": "1", "standalone": "", "accept": ""},
    ]
    summary = summarize(rows)
    assert summary["local"]["rates"]["theme_hit"] == 0.0
    assert summary["local"]["rates"]["standalone"] == 1.0
    assert summary["local"]["rates"]["accept"] == 0.5
    assert summary["topic"]["rates"]["theme_hit"] == 1.0
    assert summary["topic"]["rates"]["accept"] == 1.0
    assert summary["topic"]["rates"]["standalone"] is None


def test_rated_rows_are_matched_back_to_their_modes():
    rows, key = blind(
        [harness.Result("revise", "s1", "t", [harness.Pick(0, 30, "a", 50, "revision")])]
    )
    rated = [{"item": row["item"], "theme_hit": 1} for row in rows]
    rated.append({"item": "nope", "theme_hit": 1})
    matched = rate_rows(rated, key)
    assert [row["mode"] for row in matched] == ["revise"]


def test_evaluate_runs_every_mode_for_every_request(monkeypatch):
    _serve(monkeypatch, {"picks": [{"index": 1, "title": "t", "score": 10}]})
    results = evaluate([SOURCE], [REQUEST], model=None, window_seconds=30)
    assert [result.mode for result in results] == ["local", "topic", "revise"]


def test_the_cli_writes_results_sheet_and_key(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_manifest(), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "results.json"
    sheet = tmp_path / "blind.csv"
    key = tmp_path / "key.json"
    assert main([
        str(manifest),
        "--mode", "local",
        "--out", str(out),
        "--sheet", str(sheet),
        "--key", str(key),
    ]) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["requests"] == 1
    assert len(payload["results"]) == 1
    assert payload["results"][0]["mode"] == "local"
    lines = sheet.read_text(encoding="utf-8").strip().splitlines()
    assert lines[0].startswith("item,")
    assert len(lines) == 2
    assert "local" in {entry["mode"] for entry in json.loads(key.read_text(encoding="utf-8")).values()}


def test_the_cli_summarises_a_rated_sheet(tmp_path, capsys):
    key = tmp_path / "key.json"
    key.write_text(json.dumps({"c001": {"mode": "topic", "pick": 1}}), encoding="utf-8")
    ratings = tmp_path / "rated.csv"
    ratings.write_text(
        "item,source,topic,title,start,end,seconds,theme_hit,standalone,accept\n"
        "c001,s1,微服务,标题,0,30,30,1,1,1\n",
        encoding="utf-8",
    )
    assert main(["--ratings", str(ratings), "--key", str(key)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["topic"]["rates"]["accept"] == 1.0
