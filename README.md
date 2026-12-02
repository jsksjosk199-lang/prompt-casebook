# Prompt Casebook

Check whether your edited prompt broke a behavior that used to pass. Keep a small casebook of promises, compare two captured runs, and get a report that points to the exact record and failed rule.

**Runs offline with Python 3.10+.** Use the standalone CLI or install the included [Agent Skill](skills/prompt-casebook/SKILL.md) in a compatible agent.

## Try it

From this repository:

```sh
python skills/prompt-casebook/scripts/casebook.py examples/cases.jsonl examples/baseline.jsonl examples/candidate.jsonl
```

The bundled run returns exit code 1 and shows these results:

| Case | Result | Evidence |
| --- | --- | --- |
| `refund-email` | Regression | The candidate lost the required phrase and added an excluded phrase. |
| `ticket-route` | Improved | The candidate now sets `/queue` to `billing`. |
| `inventory-json` | Regression | The candidate capture is missing, and this case passed in the baseline. |
| `handoff-tone` | Stable pass | Both captures contain the required phrase. |

Add `--format json` for a report with source line numbers, case states, and rule locations. Reports identify failed rules by index or pointer and omit captured output and expected values.

## Build a casebook

Create one UTF-8 JSON object per line in each of three files. Use the same stable case ID in the check and in each capture. The baseline and candidate should use the same inputs. Record each model response exactly as delivered in an `output` string, including any formatting the model returned.

Case example:

```json
{"id":"route-ticket","contains":["billing"],"excludes":["PLACEHOLDER"],"json_equals":{"/queue":"billing","/tags/0":"refund"}}
```

Capture example:

```json
{"id":"route-ticket","output":"{\"queue\":\"billing\",\"tags\":[\"refund\"]}"}
```

| Field | Rule |
| --- | --- |
| `id` | Letters, digits, dots, underscores, and hyphens. Start with a letter or digit. IDs are case-sensitive and unique per file. |
| `contains` | Every literal substring must occur in the output. Matching is case-sensitive. |
| `excludes` | Every literal substring must be absent from the output. Matching is case-sensitive. |
| `json_equals` | Each pointer must resolve and equal its declared value. An empty pointer tests the root. A field containing `null` differs from a missing field. Types are checked recursively, including integer versus decimal. |

A case needs at least one assertion. For JSON checks the entire captured output must be a JSON value, with optional surrounding whitespace. The pointer syntax supports escaped object keys and array indexes. See [JSON Pointer (RFC 6901)](https://datatracker.ietf.org/doc/html/rfc6901).

Record IDs absent from the casebook appear under unregistered in the report. Missing baselines are visible and allow new passing cases.

## Use it in CI

| Exit | Meaning |
| --- | --- |
| `0` | Every expected candidate case passed and all candidate captures are registered. |
| `1` | A candidate case failed, is missing, or lacks a case definition. |
| `2` | An input is invalid or unreadable. |

Write assertions for observable promises such as required wording and response fields. Take model quality, factual accuracy, and the comparability of captures into account during human review. Run the included tests with `python -B -m unittest discover -s tests -v`.
