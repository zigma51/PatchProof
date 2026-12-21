# Live integration — December 21, 2026

Fixture: `slugify-uppercase-hex`, parent revision `bc388221e3b48a0d33fc64090acb3985ba955fdf`. Model: `openai/gpt-6-luna` via AICredits. Prompt: `repair-v2` for the successful runs. This is one historical bug and repeated live development attempts.

| Run | Observed result |
|---|---|
| Initial live model | Tool budget exhausted after repeated regression argument rejection. |
| Second attempt | Independent checks rejected the first candidate; token budget expired after the second candidate was proposed. |
| Third attempt | Independent checks rejected the first candidate; revised candidate passed all checks. Its trace was exported after the self-hosted collector became available. |
| Final live run | First candidate passed all checks; trace exported automatically. |

Final run ID: `f10d8d3b-1007-4cc7-b315-a95b9da2d7c6`. The Future AGI trace ID `656534127ccf4b9da5b2cc98f02f5279` was retrieved from the self-hosted dashboard API with HTTP 200. The trace contained 31 spans, 12 model calls, 35,719 reported tokens and a duration of 16.691 seconds. The trace journal included the host check results and the run ID.

| Check | Result |
|---|---|
| Original baseline | 105/105 passed |
| Reproduction | 1 assertion failed as expected |
| Frozen regression on candidate | 1/1 passed |
| Original suite on candidate | 105/105 passed |
| Independent checks | 7/7 passed |
| Host verdict | Awaiting explicit human approval |

The third run demonstrated a real model-driven retry. Its first candidate changed legacy behavior and was rejected by independent tests. Its second passed all seven checks. The trace contained 39 spans, 14 model calls, 45,092 reported tokens and 23.873 seconds of recorded duration. Its export occurred after the run and was marked as a retry export.

The local Future AGI faithfulness metric on the third run returned approximate scores of 0.2 and 0.4 for the two hypotheses. The metric uses word overlap without optional NLI dependencies; these scores are retained as observed and do not change the deterministic verdict. Raw run records, traces and credentials are local and ignored by Git.
