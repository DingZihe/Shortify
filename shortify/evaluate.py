"""A small evaluation harness for selection strategies.

It answers one question with numbers instead of opinions: given the same
transcript and the same request, which of these three ways of choosing clips
works best?

``local``   the rule score alone; the topic is ignored. The baseline.
``topic``   the rule score with the topic boost, then one model call for
            ranking and titles.
``revise``  the same shortlist, then the boundary revision (up to two calls).

The harness only selects: no video is cut, so a run costs model calls and
seconds, not ffmpeg. Its output is a results file plus a *blind* sheet — the
clips shuffled with their mode hidden — so a person can rate them without
knowing which method produced which.

Manifest (JSON):

    {
      "sources": [{"id": "s1", "duration": 1800.0,
                   "segments": [{"start": 0.0, "end": 5.0, "text": "…"}]}],
      "requests": [{"source": "s1", "topic": "为什么放弃微服务",
                    "min_seconds": 45, "max_seconds": 60, "limit": 3}]
    }
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from .select import llm as llm_module
from .select import revisions as revision_step
from .select.llm import LlmError, rerank
from .select.picker import pick, short_title
from .select.scoring import score_window
from .select.topic import apply as apply_topic
from .select.types import Pick, Segment, Window
from .select.windows import build_windows

MODES = ("local", "topic", "revise")
RATING_COLUMNS = ("theme_hit", "standalone", "accept")


@dataclass(frozen=True)
class Source:
    id: str
    duration: float
    segments: tuple[Segment, ...]


@dataclass(frozen=True)
class Request:
    source: str
    topic: str
    min_seconds: float = 15.0
    max_seconds: float = 60.0
    limit: int = 3


@dataclass(frozen=True)
class Model:
    base_url: str
    name: str
    api_key: str = ""


@dataclass
class Result:
    mode: str
    source: str
    topic: str
    picks: list[Pick] = field(default_factory=list)
    calls: int = 0
    seconds: float = 0.0
    note: str = ""

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["picks"] = [asdict(pick) for pick in self.picks]
        return payload


def load_manifest(payload: dict) -> tuple[list[Source], list[Request]]:
    """Parse and validate a manifest; raises ValueError with a readable line."""
    if not isinstance(payload, dict):
        raise ValueError("the manifest must be a JSON object")
    raw_sources = payload.get("sources")
    raw_requests = payload.get("requests")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("the manifest needs a non-empty \"sources\" list")
    if not isinstance(raw_requests, list) or not raw_requests:
        raise ValueError("the manifest needs a non-empty \"requests\" list")

    sources: list[Source] = []
    for item in raw_sources:
        try:
            identifier = str(item["id"])
            duration = float(item["duration"])
            segments = tuple(
                sorted(
                    (
                        Segment(float(part["start"]), float(part["end"]), str(part["text"]))
                        for part in item.get("segments", [])
                    ),
                    key=lambda segment: segment.start,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"bad source entry: {item!r}") from exc
        if not identifier or duration <= 0:
            raise ValueError(f"source {identifier!r} needs an id and a positive duration")
        sources.append(Source(id=identifier, duration=duration, segments=segments))

    known = {source.id for source in sources}
    requests: list[Request] = []
    for item in raw_requests:
        try:
            source_id = str(item["source"])
            topic = str(item.get("topic", "")).strip()
            request = Request(
                source=source_id,
                topic=topic,
                min_seconds=float(item.get("min_seconds", 15.0)),
                max_seconds=float(item.get("max_seconds", 60.0)),
                limit=int(item.get("limit", 3)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"bad request entry: {item!r}") from exc
        if source_id not in known:
            raise ValueError(f"request names an unknown source: {source_id!r}")
        if request.max_seconds <= request.min_seconds:
            raise ValueError(f"request for {source_id!r} has an empty duration band")
        if request.limit <= 0 or not topic:
            raise ValueError(f"request for {source_id!r} needs a topic and a positive limit")
        requests.append(request)
    return sources, requests


class _Counter:
    """Counts the model calls a single run actually makes."""

    def __init__(self) -> None:
        self.n = 0

    def __enter__(self):
        self._original = llm_module.ask_json
        self._original_revisions = revision_step.ask_json
        counter = self

        def counted(prompt, **kwargs):
            counter.n += 1
            return counter._original(prompt, **kwargs)

        llm_module.ask_json = counted
        revision_step.ask_json = counted
        return self

    def __exit__(self, *args):
        llm_module.ask_json = self._original
        revision_step.ask_json = self._original_revisions
        return False


def _local_picks(
    source: Source,
    request: Request,
    *,
    topic: bool,
    window_seconds: float,
    overlap_seconds: float,
) -> list[tuple[Window, Pick]]:
    windows = build_windows(
        list(source.segments), target=window_seconds, overlap=overlap_seconds
    )
    for window in windows:
        score_window(window, position=window.start / max(1.0, source.duration))
    if topic and request.topic:
        apply_topic(windows, request.topic)
    chosen = pick(
        windows,
        limit=request.limit,
        min_seconds=request.min_seconds,
        max_seconds=request.max_seconds,
        total=source.duration,
    )
    pairs = [
        (
            window,
            Pick(
                start=window.start,
                end=window.end,
                title=short_title(window.text, window.start),
                score=window.score,
                basis="transcript",
            ),
        )
        for window in chosen
    ]
    return pairs


def _titled(pairs, request: Request, model: Model) -> tuple[list[Pick], str]:
    if not pairs:
        return [], ""
    texts = [window.text for window, _pick in pairs]
    try:
        suggestions = rerank(
            texts,
            base_url=model.base_url,
            model=model.name,
            api_key=model.api_key,
            limit=len(texts),
            topic=request.topic,
        )
    except LlmError as exc:
        return [pick for _window, pick in pairs], f"model failed: {exc}"
    by_index = {suggestion.index: suggestion for suggestion in suggestions}
    picks = []
    for position, (_window, pick) in enumerate(pairs, start=1):
        suggestion = by_index.get(position)
        if suggestion is None:
            picks.append(pick)
        else:
            picks.append(
                Pick(
                    start=pick.start,
                    end=pick.end,
                    title=suggestion.title,
                    score=suggestion.score,
                    basis="model",
                )
            )
    return picks, ""


def _revised(
    source: Source, pairs, request: Request, model: Model
) -> tuple[list[Pick], str]:
    if not pairs:
        return [], ""
    windows = [window for window, _pick in pairs]
    context, surroundings = revision_step.neighbourhood(
        source.segments, windows[0].start, windows[-1].end
    )
    try:
        revisions = revision_step.propose(
            topic=request.topic,
            candidates=[(window.start, window.end) for window in windows],
            context=context,
            neighbours=surroundings,
            total=source.duration,
            min_seconds=request.min_seconds,
            max_seconds=request.max_seconds,
            base_url=model.base_url,
            model=model.name,
            api_key=model.api_key,
        )
    except revision_step.NoAnswer as exc:
        return [], f"no answer: {exc}"
    except LlmError as exc:
        return [pick for _window, pick in pairs], f"revision failed: {exc}"

    picks = []
    for revision in revisions[: request.limit]:
        score = max(
            (
                window.score
                for window in windows
                if min(revision.end, window.end) > max(revision.start, window.start)
            ),
            default=0.0,
        )
        picks.append(
            Pick(
                start=revision.start,
                end=revision.end,
                title=revision.title,
                score=score,
                basis="revision",
            )
        )
    return picks, ""


def run_one(
    mode: str,
    source: Source,
    request: Request,
    model: Model | None,
    *,
    window_seconds: float = 90.0,
    overlap_seconds: float = 25.0,
) -> Result:
    """Select for one source and one request with one strategy."""
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode!r}")
    started = time.perf_counter()
    note = ""
    calls = 0

    pairs = _local_picks(
        source,
        request,
        topic=mode != "local",
        window_seconds=window_seconds,
        overlap_seconds=overlap_seconds,
    )
    picks = [pick for _window, pick in pairs]

    if mode != "local":
        if model is None:
            note = "no model configured: topic boost only"
        else:
            with _Counter() as counter:
                if mode == "topic":
                    picks, note = _titled(pairs, request, model)
                else:
                    picks, note = _revised(source, pairs, request, model)
            calls = counter.n

    return Result(
        mode=mode,
        source=source.id,
        topic=request.topic,
        picks=picks,
        calls=calls,
        seconds=round(time.perf_counter() - started, 3),
        note=note,
    )


def evaluate(
    sources: Sequence[Source],
    requests: Sequence[Request],
    *,
    modes: Sequence[str] = MODES,
    model: Model | None = None,
    window_seconds: float = 90.0,
    overlap_seconds: float = 25.0,
) -> list[Result]:
    by_id = {source.id: source for source in sources}
    results: list[Result] = []
    for request in requests:
        source = by_id[request.source]
        for mode in modes:
            results.append(
                run_one(
                    mode,
                    source,
                    request,
                    model,
                    window_seconds=window_seconds,
                    overlap_seconds=overlap_seconds,
                )
            )
    return results


def blind(
    results: Sequence[Result], *, seed: int = 0
) -> tuple[list[dict], dict[str, dict]]:
    """Shuffle the picks, hide the mode, and return (sheet rows, key)."""
    entries: list[dict] = []
    for result in results:
        for position, pick in enumerate(result.picks, start=1):
            entries.append(
                {
                    "mode": result.mode,
                    "source": result.source,
                    "topic": result.topic,
                    "pick": position,
                    "title": pick.title,
                    "start": pick.start,
                    "end": pick.end,
                    "seconds": round(pick.end - pick.start, 2),
                }
            )
    random.Random(seed).shuffle(entries)

    rows: list[dict] = []
    key: dict[str, dict] = {}
    for index, entry in enumerate(entries, start=1):
        label = f"c{index:03d}"
        rows.append(
            {
                "item": label,
                "source": entry["source"],
                "topic": entry["topic"],
                "title": entry["title"],
                "start": entry["start"],
                "end": entry["end"],
                "seconds": entry["seconds"],
                **{column: "" for column in RATING_COLUMNS},
            }
        )
        key[label] = {
            "mode": entry["mode"],
            "source": entry["source"],
            "topic": entry["topic"],
            "pick": entry["pick"],
        }
    return rows, key


def summarize(rows: Iterable[dict]) -> dict:
    """Rates per mode from rated rows (``mode`` plus the three rating columns)."""
    buckets: dict[str, dict] = {}
    for row in rows:
        mode = str(row.get("mode") or "unknown")
        bucket = buckets.setdefault(
            mode,
            {
                "n": 0,
                "rated": {column: 0 for column in RATING_COLUMNS},
                "yes": {column: 0 for column in RATING_COLUMNS},
            },
        )
        bucket["n"] += 1
        for column in RATING_COLUMNS:
            value = str(row.get(column, "")).strip().lower()
            if value in {"0", "1"}:
                bucket["rated"][column] += 1
                bucket["yes"][column] += int(value)
    for bucket in buckets.values():
        bucket["rates"] = {
            column: (
                round(bucket["yes"][column] / bucket["rated"][column], 3)
                if bucket["rated"][column]
                else None
            )
            for column in RATING_COLUMNS
        }
    return buckets


def rate_rows(sheet_rows: list[dict], key: dict[str, dict]) -> list[dict]:
    """Attach the hidden mode to rated sheet rows."""
    rated: list[dict] = []
    for row in sheet_rows:
        hidden = key.get(str(row.get("item", "")))
        if hidden is None:
            continue
        rated.append({**row, "mode": hidden["mode"]})
    return rated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare selection strategies on a manifest.")
    parser.add_argument("manifest", nargs="?", default="",
                        help="JSON manifest (see the module docstring)")
    parser.add_argument("--mode", action="append", choices=MODES, dest="modes",
                        help="strategy to run (repeatable; default: all)")
    parser.add_argument("--model-url", default="", help="OpenAI-compatible base URL")
    parser.add_argument("--model-name", default="", help="model name")
    parser.add_argument("--model-key", default="", help="API key for that endpoint")
    parser.add_argument("--seed", type=int, default=0, help="shuffle seed for the blind sheet")
    parser.add_argument("--out", default="", help="write results JSON here")
    parser.add_argument("--sheet", default="", help="write the blind CSV here")
    parser.add_argument("--key", default="", help="write the blind key JSON here")
    parser.add_argument("--ratings", default="",
                        help="summarise a rated sheet instead of running a manifest")
    args = parser.parse_args(argv)

    if args.ratings:
        key_path = Path(args.key or "blind-key.json")
        if not key_path.exists():
            print(f"key file not found: {key_path}", file=sys.stderr)
            return 2
        hidden = json.loads(key_path.read_text(encoding="utf-8"))
        with open(args.ratings, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        print(json.dumps(summarize(rate_rows(rows, hidden)), indent=2, ensure_ascii=False))
        return 0

    if not args.manifest:
        parser.error("provide a manifest, or --ratings with --key")

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    sources, requests = load_manifest(manifest)
    model = (
        Model(base_url=args.model_url, name=args.model_name, api_key=args.model_key)
        if args.model_url and args.model_name
        else None
    )
    results = evaluate(
        sources, requests, modes=tuple(args.modes or MODES), model=model
    )

    payload = {
        "sources": [source.id for source in sources],
        "requests": len(requests),
        "model": asdict(model) if model else None,
        "results": [result.to_dict() for result in results],
    }
    if args.out:
        Path(args.out).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    rows, key = blind(results, seed=args.seed)
    if args.sheet:
        with open(args.sheet, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else ["item"])
            writer.writeheader()
            writer.writerows(rows)
    if args.key:
        Path(args.key).write_text(
            json.dumps(key, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    for result in results:
        print(
            f"{result.mode:7} {result.source}  picks={len(result.picks)}  "
            f"calls={result.calls}  {result.seconds:.2f}s"
            + (f"  ({result.note})" if result.note else "")
        )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
