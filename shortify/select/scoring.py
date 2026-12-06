"""A local, explainable score for a candidate window.

No model is required to rank a transcript: the cues that make a moment worth
watching are linguistic, and counting them is cheap, deterministic and easy to
argue with. A configured model (``select.llm``) may reorder the shortlist
afterwards; this is the floor it starts from, and the whole selector when no
model is configured.

The cue lists carry Chinese as well as English. Two details matter there:

- Recognisers often emit no punctuation, so the interrogatives themselves count
  as a question (``为什么``, ``怎么``, ``吗``) and not only the marks ``?``/``？``.
- Density is measured with ``words_in``, which counts CJK characters as well as
  Latin words. A Chinese window that used to read as zero words and took the
  "sparse speech" penalty now scores on the same scale as an English one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .types import Window, words_in

# label, pattern, weight, contribution cap
CUES: tuple[tuple[str, str, float, float], ...] = (
    (
        "question",
        r"\?|？|为什么|為什麼|怎么|怎麼|如何|是什么|是什麼|难道|難道|是不是|"
        r"多少|哪个|哪個|哪些|吗|嗎|呢",
        9.0,
        18.0,
    ),
    (
        "second person",
        r"\b(you|your|you're|you'll|yours)\b|你|您|你们|你們",
        5.0,
        15.0,
    ),
    (
        "numbers",
        r"\d+(?:[.,]\d+)?%?|百分之|"
        r"[一二三四五六七八九十百千万億亿两兩]{2,}|"
        r"[一二三四五六七八九十百千万億亿两兩](?:个|個|次|年|月|日|元|块|塊|"
        r"分钟|分鐘|小时|小時|倍|万|萬|亿|億|%)|"
        r"\b(one|two|three|four|five|ten|twenty|hundred|thousand|million|billion)\b",
        4.0,
        12.0,
    ),
    (
        "curiosity",
        r"\b(secret|nobody|never|mistake|truth|why|how|actually|worst|best|free|"
        r"easy|stop|warning|everyone|almost)\b|"
        r"秘密|没人|沒人|从不|從不|错误|錯誤|真相|其实|其實|最差|最好|免费|免費|"
        r"简单|簡單|别再|別再|警告|关键|關鍵|核心|踩坑|坑|原理|本质|本質|内幕|內幕|"
        r"误区|誤區|干货|乾貨",
        4.5,
        13.5,
    ),
    (
        "contrast",
        r"\b(but|however|instead|unless|except|although)\b|"
        r"但是|不过|不過|然而|反而|而是|相反|除非|虽然|雖然|即使",
        3.0,
        6.0,
    ),
    (
        "concrete opener",
        r"\b(here's|listen|look|imagine|watch|think about)\b|"
        r"这里|這裡|想想|比如|举个例子|舉個例子|注意|记住|記住|重点是|重點是|首先",
        4.0,
        8.0,
    ),
)

PENALTIES: tuple[tuple[str, str, float, float], ...] = (
    (
        "filler",
        r"\b(um+|uh+|erm+|hmm+|you know|sort of|kind of)\b|"
        r"(?:嗯|呃|啊|哦)+|那个那个|那個那個|就是说|就是說|然后呢|然後呢",
        -3.0,
        -9.0,
    ),
    (
        "housekeeping",
        r"\b(subscribe|smash|patreon|sponsor|today's video)\b|"
        r"点赞|點讚|关注一下|關注一下|点关注|點關注|订阅|訂閱|投币|投幣|"
        r"收藏|三连|三連|转发|轉發|赞助|贊助|广告|廣告|小铃铛|小鈴鐺|求关注|求關注",
        -6.0,
        -12.0,
    ),
)


@dataclass(frozen=True)
class Score:
    value: float
    reasons: tuple[str, ...] = ()


def _density(text: str, duration: float) -> float:
    return words_in(text) / duration if duration > 0 else 0.0


def score(text: str, duration: float, *, position: float = 0.5) -> Score:
    """Score one window, 0-100, with the reasons that moved it.

    ``position`` is where the window sits in the source, 0-1. The opening of a
    recording is usually setup, so it is discounted rather than encouraged.
    """
    lowered = " " + text.lower() + " "
    total = 12.0
    reasons: list[str] = []

    for label, pattern, weight, cap in CUES:
        hits = len(re.findall(pattern, lowered))
        if not hits:
            continue
        added = min(cap, hits * weight)
        total += added
        reasons.append(f"{label} x{hits}")

    for label, pattern, weight, cap in PENALTIES:
        hits = len(re.findall(pattern, lowered))
        if not hits:
            continue
        total += max(cap, hits * weight)
        reasons.append(f"{label} x{hits}")

    density = _density(text, duration)
    if density >= 2.4:
        total += 8
        reasons.append("dense speech")
    elif density >= 1.6:
        total += 3
    elif density < 0.9:
        total -= 6
        reasons.append("sparse speech")

    if 22.0 <= duration <= 48.0:
        total += 7
        reasons.append("good length")
    elif duration <= 8.0:
        total -= 10
        reasons.append("too short")

    if position < 0.08:
        total -= 6
        reasons.append("cold open")

    return Score(value=round(max(0.0, min(100.0, total)), 1), reasons=tuple(reasons))


def score_window(window: Window, *, position: float = 0.5) -> Window:
    result = score(window.text, window.duration, position=position)
    window.score = result.value
    window.reasons = result.reasons
    return window
