"""Optional re-ranking and titling through an OpenAI-compatible endpoint.

The local score is deliberately simple, and it is the whole selector when no
model is configured. When one is, it is asked one narrow question: given these
numbered windows, which read best as a standalone short, and what would you
call them. It cannot add a moment the selector did not offer, and any answer
that does not parse is ignored — a model is an improvement here, never a
dependency.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

DEFAULT_TIMEOUT = 30.0
MAX_TEXT = 600           # characters of each window sent to the model
MAX_TITLE = 64

PROMPT = """\
You are choosing short vertical clips from one long video.

Below are numbered candidate moments, each with the words spoken in it. Pick
the ones that stand on their own: a complete thought, a reason to keep
watching, no need for what came before.

Answer with JSON only, in this shape:
{{"picks": [{{"index": 1, "title": "...", "score": 87}}]}}

Rules:
- "index" is the number of a candidate above, never one you invented.
- Pick at most {limit}.
- "title" is at most 9 words, in the language of the transcript, without
  surrounding quotes and without a number prefix.
- "score" is 0-100 and must order your picks, best first.

Candidates:
{candidates}
"""


class LlmError(RuntimeError):
    """The endpoint did not answer, or did not answer understandably."""


@dataclass(frozen=True)
class Suggestion:
    index: int          # 1-based position in the candidate list
    title: str
    score: float


def _candidates(texts: list[str]) -> str:
    lines = []
    for position, text in enumerate(texts, start=1):
        body = " ".join(str(text or "").split())[:MAX_TEXT]
        lines.append(f"#{position}: {body or '(silent)'}")
    return "\n".join(lines)


def _strip_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _request_body(model: str, prompt: str, *, json_mode: bool) -> dict:
    body = {
        "model": model,
        "temperature": 0.2,
        "messages": [{"role": "user", "content": prompt}],
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    return body


def _post(url: str, body: dict, api_key: str, timeout: float) -> str:
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise LlmError(f"HTTP {exc.code} from the model endpoint") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise LlmError(f"the model endpoint is unreachable ({exc})") from exc


def ask_json(
    prompt: str,
    *,
    base_url: str,
    model: str,
    api_key: str = "",
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """One request, parsed as a JSON object. Raises :class:`LlmError`."""
    url = f"{base_url.rstrip('/')}/chat/completions"
    try:
        raw = _post(url, _request_body(model, prompt, json_mode=True), api_key, timeout)
    except LlmError:
        raw = _post(url, _request_body(model, prompt, json_mode=False), api_key, timeout)
    try:
        payload = json.loads(_strip_fences(raw))
    except json.JSONDecodeError as exc:
        raise LlmError("the model answered something that is not JSON") from exc
    if not isinstance(payload, dict):
        raise LlmError("the answer is not a JSON object")
    return payload


def rerank(
    texts: list[str],
    *,
    base_url: str,
    model: str,
    api_key: str = "",
    limit: int = 5,
    topic: str = "",
    timeout: float = DEFAULT_TIMEOUT,
) -> list[Suggestion]:
    """Ask the model to rank and title the candidates. Raises :class:`LlmError`."""
    candidates = [text for text in texts if str(text or "").strip()]
    if not candidates or limit <= 0:
        return []

    wanted = (topic or "").strip()
    topic_line = (
        f"\nThe creator asked for: {wanted}\n"
        "A candidate that does not answer that request scores 0.\n"
        if wanted
        else ""
    )
    prompt = PROMPT.format(
        limit=max(1, min(limit, len(candidates))),
        candidates=_candidates(texts),
        topic=topic_line,
    )
    payload = ask_json(
        prompt, base_url=base_url, model=model, api_key=api_key, timeout=timeout
    )
    picks = payload.get("picks")
    if not isinstance(picks, list):
        raise LlmError("the answer has no list of picks")

    attempts: dict[int, Suggestion] = {}
    for item in picks:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if not 1 <= index <= len(texts) or index in attempts:
            continue
        title = " ".join(str(item.get("title") or "").split())[:MAX_TITLE].strip(" \"'")
        if not title:
            continue
        try:
            score = max(0.0, min(100.0, float(item.get("score"))))
        except (TypeError, ValueError):
            score = 0.0
        attempts[index] = Suggestion(index=index, title=title, score=round(score, 1))

    if not attempts:
        raise LlmError("the answer contained no usable pick")
    return sorted(attempts.values(), key=lambda suggestion: -suggestion.score)
