# Optional short-line candidates

[Rendering](render.md) · [Research findings](../research/quality.md#finding-23) · [QA](qa.md)

`qa.py shorttakes` is an explicit actor/OmniVoice experiment; the normal runner
does not invoke it. Choose zero-based line indices before looking at generated
results. Eligibility is at most 1.5 seconds from the first to last detected
source speech inside the directed window, not the window or WAV duration.
The part must stay unready and have a complete normal concise render from the
current client. Keep its wording, voices, reference bytes and render rules fixed.

For a controlled comparison, archive the first render before normal QA repairs:

```text
python scripts/qa.py shorttakes example-01 --lines 1,3 --archive-baseline
```

Then complete normal isolated QA, its conditional fresh take and best-prior-take
restoration. Capture that control with `--capture-control`; `--control-cost`
accepts a JSON manifest of the generation and QA cost receipts. Restore the
common first render with `--restore-baseline` before measuring the trial:

```text
python scripts/qa.py shorttakes example-01 --lines 1,3 --candidates 3
```

Three means the archived first take plus two extra seeded takes. Each extra uses
a private clone profile with identical reference bytes/text and a persisted seed.
Fixed seeds disable native multi-row batching. Generation, profiles, settings,
hash-bound hearings and selection evidence stay under the part's `shorttakes/`;
matching resumes reuse them. A changed source, wording, reference or policy
invalidates that comparison. Repeated identical lines need distinct `take` fields.
An initial render that cannot assemble counts as a producer failure. Preserve
its takes, logs and costs; declare a repaired comparison context that records
reused takes before continuing.

Selected-only generation also saves a durable before-state and command/task
outcome receipt. A lost POST response or event stream can leave the backend
writing after the client exits. An unknown outcome stops the trial and blocks
generation, capture, restore and apply for that part. Keep the active receipt
and before-state; explicit reconciliation needs terminal backend evidence and
verified audio/settings restoration. Process exit, elapsed time and successful
metrics alone do not establish that the writer has stopped.

The selector rejects transcription/meaning failures, missing speech, clipping,
underfill and audio that reaches the next protected English or retained-original
turn. Speech end determines endpoint quality; a reverb tail cannot fill missing
words. Audible tails still count against the protected boundary. Validity comes
first, then endpoint error; timing alone must improve by at least 100 ms to
replace a valid baseline. Ties retain the baseline, then the lower ordinal.
Correct transcription cannot establish acting or voice likeness.

Blind preference can disagree with both transcription scores and endpoint
rankings. Keep an acceptable baseline when the only proposed gain is a closer
endpoint; review the performance before applying that replacement. A preferred
take can still have an unresolved word error. Record preference and correctness
separately, and use extra candidates to address supported defects.

Measurement restores the baseline. `--apply` explicitly installs the measured
choice and matching metadata; `--apply-control` restores the archived normal
repair result. Exit 2 reports unresolved lines, with evidence retained. Rephrase
or correct a checked window rather than generating candidates indefinitely.
After installation, check actual fit, current-take transcription, handoffs and
the finished mix as usual. If a later fill or repair changes a take, its archived
selection is no longer proof of the current audio.

For experiment costs, `dub.py generate` and `qa.py lines` accept `--metrics PATH`.
Use distinct files per attempt, including failures. Report common first-render
costs, control repairs, trial extras, QA, remixes and restoration separately;
GPU reservation, backend-task and model timings overlap and must not be added
as active GPU compute. Ordinary behavior remains the default pending evidence.
Both commands also accept `--only` for zero-based indices. Generation requires
every current line ID to have a complete natural-rate baseline; after changing
wording, use ordinary incremental generation to create its new ID. Selected-only
QA leaves the other lines' repair counters alone.
