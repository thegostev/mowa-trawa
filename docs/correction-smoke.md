# Correction smoke test (LAG-256)

One Polish sentence through every shortlisted model, so the ids, the key and the latency
are all checked in one command before anything bigger runs. The output is meant to be
read by eye; the numbers are recorded.

## Run

The key comes from `OLLAMA_API_KEY` (or the `.env` that `config.toml`'s
`[secrets] env_path` points at), same as `make live`.

```bash
# Plan only: model ids, sentence, expected answer. No API call, nothing spent.
.venv/bin/python scripts/spike/correction_smoke.py --dry-run

# One correction per shortlist default, printed as a table.
.venv/bin/python scripts/spike/correction_smoke.py

# Pick models, or write the numbers down for the ticket.
.venv/bin/python scripts/spike/correction_smoke.py --models glm-5.2 gemma4:31b
.venv/bin/python scripts/spike/correction_smoke.py --out ~/correction-smoke.json
```

The sentence defaults to the first verified record in `data/golden/corrections.jsonl`,
so the `match` column is meaningful. `--sentence` replaces it; with no verified answer,
the column shows `—` and the answer is read by eye.

## What the table says

| Column | Meaning |
| --- | --- |
| `model` | Shortlist id, as `/v1/models` serves it |
| `status` | `ok`, or `error` with the exception in the last column |
| `latency` | Wall time of the whole `LLMClient` call, retries included |
| `match` | `hit` when the answer equals the verified correction (or an accepted alternative), else `miss` |
| `corrected` | The model's Polish, or the error |

The summary line gives p50 and slowest latency; compare that with the 15-minute daily
session budget. Every attempt is also in `llm_calls` under job `smoke:correction`, so
tokens and retries stay readable later:

```sql
SELECT model, status, latency_ms FROM llm_calls
WHERE job = 'smoke:correction' ORDER BY id;
```

## Notes

- **The ticket's `:cloud` ids are stale.** `qwen3.5:cloud`, `glm-5.2:cloud`,
  `deepseek-v4-flash:cloud` and `gemma4:cloud` are website tags; the OpenAI-compatible
  endpoint serves un-suffixed ids, and some were retired (LAG-319, LAG-535). The
  shortlist file `scripts/benchmark/data/models.toml` is the source of truth;
  `python -m scripts.benchmark --list-models` prints what is live.
- **The fallback is off.** The bot's `[models.fallback]` would let gemma4:31b answer a
  dead shortlisted model and the smoke would look green. The script empties that table
  for the run, so the row tells the truth about the model it names.
- Offline tests: `tests/unit/test_correction_smoke.py` (fake client, no key, no network).
