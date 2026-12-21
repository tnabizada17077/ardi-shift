# Validation guide

## What the evidence shows

The 12 historical notes contain 14 expected issues, 27 unknown-field checks and one positive link. The archive contains saved predictions. The 40 additional Azerbaijani, Russian and mixed-language notes are synthetic labels for future runs. They include ambiguous equipment, temporary fixes, explicit restrictions and a same-machine repair that should leave another issue open. Have a domain reviewer verify labels before using them for decisions.

Run `python benchmark.py` offline. It changes the E05 prediction from “no” to “unknown” in memory and then restores the archive. No API requests are made.

```mermaid
xychart-beta
    title "Safety field agreement in a controlled replay"
    x-axis ["Archive", "One error", "Restored"]
    y-axis "Correct items" 0 --> 14
    bar [14, 13, 14]
```

| Replay | Correct safety fields | Agreement | Change from archive |
|---|---:|---:|---:|
| Saved predictions | 14/14 | 100% | 0 pp |
| One injected mistake | 13/14 | 92.86% | −7.14 pp |
| Original predictions restored | 14/14 | 100% | 0 pp |

This small sample demonstrates sensitivity to one error. A single missed stop instruction warrants investigation even if an aggregate threshold is never crossed. Do not report these numbers as production accuracy.

## Diagnose an alert

The dashboard compares two consecutive windows of 10 handovers by default. The initial alert threshold is 5 percentage points. The simulator lets you change one input feature without persisting events.

![Synthetic shift in the percentage of Cyrillic notes](simulator.png)

1. Check sample size, language mix, note length, exact alias matches and changes to the equipment catalogue. Transliterated technical words can evade script detection.
2. Review low confidence, unknown assets, unsupported claims and auditor failures separately. A failed audit supplies no evidence of accuracy. Check the actual model route for fallback.
3. With authorization, run **Sİ monitorinqi** on the same versioned set and catalogue as the approved baseline. Choose 12 notes or opt into 52. **Monitorinq parametrləri** selects the reference. Historical scores are informational. Compare exact equipment, status and operation fields, unknowns, item counts and links. Pairing uses equipment first and a keyword second. Extra predictions affect count agreement. Inspect mismatches manually.
4. If safety errors appear, suspend reliance on generated handovers, use the site's manual procedure and retain the run ID and examples privately. Revert the changed prompt, catalogue or model to the last reviewed configuration in a separate copy. Preserve history. Run the same suite, inspect critical cases and verify the route before resuming. Record reviewer, timestamp and decision. Never clear a baseline to silence an alert.

## Optional paid checks

Use only approved synthetic inputs and a configured Gemini key. The following command sends at most 12 seed notes to each of two models, with no fallback or retry. It also sends up to two labelled WAV recordings to each model if present under `data/test_audio`, in filename order. Supply matching UTF-8 `.txt` references. Omit `--voice` to exclude all audio.

```powershell
python benchmark.py --live --voice
```

Use `--models FIRST_ID SECOND_ID` to override the configured extractor and auditor defaults. The report includes actual routes, median extraction latency, per-clip transcription time, word error rate and glossary hits. Empty speech results mean no scored audio. Incomplete extraction runs have no aggregate scores. The dashboard permits retries, so its request count can differ. `tests/run_eval.py --live` writes to ignored local_results.json. The separate `compare_listener.py --live` utility sends all compatible test files and can print transcripts. Keep its output private.

## Field pilot

No employee trial has been recorded. Use a supervisor-approved simulation before considering operational deployment. Pair comparable scenarios by complexity, counterbalance manual and assisted order and use an independent reviewer with a predefined answer sheet. Record failed attempts and reasons separately, including any missed critical stop. Report completion counts alongside paired metrics to avoid hiding failures.

Copy [the header](pilot_template.csv) to `pilot_private/sessions.csv`. Use one row per mode per anonymous pair, with no identifiers or incident text. Enter mode as manual or assisted. Measure total seconds from note start through acknowledgement, including review. Record review seconds separately. Count required critical facts and omissions, claims and claims traceable to evidence. Include actual provider charges in USD including retries. Ask each participant to rate ease of use from 1 to 5.

```powershell
python pilot.py pilot_private/sessions.csv
```

The calculator returns paired median time saved, median total and review times, pooled omission and traceability percentages, average cost and average rating. Zero denominators produce null. Processing time shown in the app excludes waiting for employee replies. It cannot substitute for end-to-end timing.
