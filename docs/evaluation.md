# Evaluation harness

`shortify/evaluate.py` compares the three ways of choosing clips on the same
transcript and the same request:

| mode | what it does | model calls |
|---|---|---|
| `local` | the rule score alone; the topic is ignored | 0 |
| `topic` | rule score + topic boost, then one call for ranking and titles | 1 |
| `revise` | the same shortlist, then the boundary revision | 1–2 |

It only selects. Nothing is cut or rendered, so a run costs model calls and
seconds rather than ffmpeg time — which is what makes a thirty-request
evaluation affordable.

## Manifest

```json
{
  "sources": [
    {
      "id": "talk-01",
      "duration": 1800.0,
      "segments": [
        { "start": 12.4, "end": 16.9, "text": "为什么很多团队最后放弃了微服务" }
      ]
    }
  ],
  "requests": [
    { "source": "talk-01", "topic": "为什么放弃微服务", "min_seconds": 45, "max_seconds": 60, "limit": 3 }
  ]
}
```

`segments` is a transcript in source seconds. Every request names an existing
source and must have a topic, a positive limit and a non-empty length band;
`load_manifest` refuses anything else with the reason.

## Running

```bash
# rules only: no endpoint needed
python -m shortify.evaluate manifest.json \
  --out results.json --sheet blind.csv --key blind-key.json

# with a model (any OpenAI-compatible endpoint)
python -m shortify.evaluate manifest.json \
  --model-url http://localhost:11434/v1 --model-name qwen2.5:14b \
  --out results.json --sheet blind.csv --key blind-key.json
```

`results.json` has, per request and mode, the picks, how many model calls were
made, the seconds it took, and any note (a model failure, an insufficient
answer). `blind.csv` holds every pick shuffled with its mode hidden — columns
`item, source, topic, title, start, end, seconds, theme_hit, standalone,
accept` — and `blind-key.json` maps each item back to its mode. Keep the key
away from whoever rates the sheet.

## Rating

A person watches each clip (or reads the title and span) and fills in the three
columns with `0` or `1`:

- `theme_hit` — does it answer the requested topic?
- `standalone` — is it understandable without what came before?
- `accept` — would it be used as is?

Then, with the key beside the rated sheet:

```bash
python -m shortify.evaluate --ratings rated.csv --key blind-key.json
```

Prints the rate per mode for each column. Empty cells are ignored rather than
counted as zero, so a half-rated sheet still gives honest denominators.

## What this is not

The harness has no results of its own. A real evaluation needs authorized
material, a debug/holdout split of sources made *before* looking at any output,
and both model modes run against the same model. Run it, then fill in the
numbers — the plan (`shortify-cn-plan.md`) lists this as not started, and it
stays that way until someone does it.
