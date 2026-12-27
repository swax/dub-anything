# Directing a dub

The machines separate, transcribe and synthesize. Directing is everything
between the transcript and the render: what was really said, who said it, what
it means in the target language, and exactly when it is spoken. This guide is the workflow
that produced good results, plus the traps found along the way.

Start in the repository root with [VoiceStudio's Python](../setup/environments.md).
The [agent instructions](../../AGENTS.md) cover responsibility, permissions and verification.
Use the [commands](../reference/commands.md) to run a single tool.

## Files

- [Job layout](../reference/job-layout.md) covers the library input, parts, scratch space, logs and storage.
- [Voice format](../reference/voice-format.md) describes `voices.json`, clips, borrowed casts and registers.
- [Script format](../reference/script-format.md) describes `script.json`, timing, effects, captions and signs.

## Workflow

| Phase | Page | Read it when |
|---|---|---|
| 1–2 | [Prep, draft and cast](prep-and-cast.md) | casting a show's voices, or a part brings a new character |
| 3 | [Translate and time](translate.md) | writing any part's `script.json`: every director, every part |
| 4 | [Render](render.md) | choosing render settings and references, or a render goes wrong |
| 5 | [QA](qa.md) | triaging what `qa.py lines` and the report flag |
| 6–7 | [Package and clean up](package.md) | assembling, delivering and reclaiming the job's storage |
| | [Subtitles only](subtitles.md) | a `--voices none` job, instead of 3–5 |
| | [Gotchas](gotchas.md) | before directing a show: the traps of references, windows and takes |
| | [Troubleshooting](troubleshooting.md) | the backend, GPU memory, drivers, OCR, AMD and Apple GPUs misbehave |

A director writing parts of a show already cast (a subagent on a batch of a
long film) needs this page, [script format](../reference/script-format.md), [Translate and time](translate.md),
[Gotchas](gotchas.md) and the two languages' notes.

Read the [source and target language notes](../languages/README.md) for every pair.
For a feature, follow [parallel directing](parallel.md) before assigning batches.
For step-by-step commands without the runner, see [manual operation](manual.md).

## Intake

Confirm the library file and [language pair](../languages/README.md).
Japanese to English is the default. Add an unsupported pair after [testing it](../languages/README.md#adding-a-language)
with and without per-line references. Tell the user what was added and checked and suggest a pull request.

Choose `--voices actor` for the native accent. For English, honor requests for
`--voices american` or `--voices both`. The actor track plays first with both.
Use [subtitles only](subtitles.md) for `--voices none`.

```text
scripts/dub_anything.py new <video> --director-model "<model ID>" --source <src> --target <tgt> --voices actor
```

Give `new` the original library video and pass `--director-model "<model ID>"`
with the model and version your session reports. If several models direct the
dub, list their IDs together. Use `unknown` if the ID is unavailable.
Intake copies the video into `bulk/media/source/` and records its library
path and SHA-256. Note the library path in the job's `NOTES.md`.
Look at the video's length and skim it for blocks that stay in the original
(a channel card, commercial breaks, credits) so they can be split off whole.
Keeping original audio does not exclude on-screen text: review film titles,
credits and introductory cards separately. With `--signs` or `--auto-text`,
those parts still get a text scan and can have translated `signs` with empty
`lines`; unrelated commercial text is a separate editorial choice.

Use `--whole A-B` for each block to split off intact. Choose the text options for the picture.

| Option | Use it for |
|---|---|
| `--captions` | Burned-in closed captions |
| `--subtitles` | Translations of foreign-language dialogue already on screen |
| `--signs` | Titles, diagrams, pages and other text the audience needs |
| `--auto-text` | Both caption styles and signs when uncertain |

For a later episode, add `--voices-from <slug>` and record the source cast in the job notes.

Use `scripts/dub_anything.py new ... --auto-text` when the picture's text styles
are uncertain or mixed. It reads both caption appearances and outlined bottom
subtitles with one OCR inference per changed frame, and looks for signs. The
appearance labels are not proof that text matches the spoken language: compare
the words with audio and frames before using them to correct a transcript.
Foreign-language dialogue translated in the picture may need to stay original
with translated captions. Auto detection provides evidence; the director still
decides which text the viewer needs.
The caption reading runs on every part before its draft (about 3 minutes of GPU
for a 3-minute part) and is separate from the later signs scan. When the first
parts' `subs.json` hold only credits and signs, no dialogue captions, stop it:
pause the runner (see below; it keeps `job.json` in memory and would write its old
copy back), set `"captions": false` in `job.json`, and run again. `"signs"`
stays on, so every part is still scanned for text to translate.

## Watch, pause and hold

Start `scripts/dub_anything.py run <slug> --watch` in the background.
The first draft arrives on its own. The runner prepares the rest in groups of four
and runs `audio.py second` on the CPU. The first ready part renders at once; the
others wait until every part is drafted.
Follow `scripts/dub_anything.py status <slug>` and `work/jobs/<slug>/bulk/logs/`.

To pause a long run at a completed tool step, set `DUB_PAUSE_FILE` to an absolute
marker-file path before starting `run --watch`, then create that file when a
pause is needed. The current tool and background second-opinion checks finish
before the runner exits with code 75. Remove the marker and run the same command
again to resume from saved progress. Without that variable, runs behave as usual.

To audit the finished parts before anything is packaged (current takes,
handoffs, retained original audio, signs), hold delivery:
`scripts/dub_anything.py hold <slug> --reason "<what you're checking>"`. Every
part still renders and goes through QA; when all are final, `run` logs that
delivery is held and `run --watch` keeps waiting. `status` shows the hold.
`scripts/dub_anything.py hold <slug> --release` removes it, and the next pass
assembles and delivers. A running watcher sees the marker on its next pass.

## Check a directed part

Cast the first parts with `cast.py cluster`, `media.py frames` and the job's `voices.json`.
Direct from `draft.json` and the second recognizers' log, or from
`scripts/dub.py write <part> --draft`, which prints both as rows to translate. [Answer each](../reference/script-format.md#rows-that-answer-the-draft)
by its start in `script.txt`. Check long edge skips
by hand. Snap fallback windows, consider omitted meaning, source pauses and
quiet references on every `SHORT?`, and check actual take length after synthesis.
Never pad a translation to satisfy an estimate. Use `text_us` when only the
American voice needs different wording. Add a `listen` note for every guess.
Preview signs with `scripts/media.py signs <part> --preview`. For original audio,
set `"lines": []` and still review the picture.

**Checking a part before it renders:** `scripts/qa.py check <part>` writes
`script.json` when the part's [rows](../reference/script-format.md#a-script-as-rows) changed, then runs the
structural check, `audio.py edges --apply`, `audio.py tails` and `qa.py fit` in each of the
job's voices in one pass, and prints only what needs a look: `!` on what must
be fixed (`OVER?`, `risk` on a window under 1 s, a window that runs past the part's end, a broken script, `FAST`,
`LONG` and `SPLIT?` in subtitles), the rest to review (`SHORT?`, `EARLY?`, `LEFT?`, `SAID?`, `CAST?`, edges left alone, wet
lines, a reference off in pace or pitch, the lines falling back to the character's reference
and why). Read all of it: a filter for the marks you know hides the others. It
rewrites any windows moved by `audio.py edges`, so re-read those lines before editing them.
Fix, run it again, and `scripts/qa.py check <part> --ready` marks the part ready
once nothing must be fixed. A tool never writes over a script saved since it
read it: if you save while `qa.py check`, `audio.py edges --apply` or `cast.py register`
works, it writes nothing (or leaves the ready mark off) and says to run it
again. A `script.json` that isn't valid JSON doesn't stop `run`: the part
waits, `status` shows `INVALID SCRIPT`, and after a minute `run --watch` stops
for you as it does for a blocked part. Each tool can also run on its own. Use `--all` to print every line.

## When the runner stops

| Result | Action |
|---|---|
| 0 from `run --watch` | Check the published file and report. A single pass without `--watch` can also finish while waiting for scripts. |
| 2 | Inspect `status` and the failing step in the logs. |
| 75 | A requested pause completed. Remove the marker and resume. |

A part may be blocked by a line that does not fit or a render that failed twice. Fix the script and start `run --watch` again; the part
renders again by itself. A block is logged as `BLOCKED` the moment it
happens, and the run goes on with every other part that can render or
prepare: it stops only when that part is still blocked and nothing else is
left to do. So watch the log for `BLOCKED` and fix the script at once: a
block fixed while the machine is busy never stops the run. A part you rewrite while it renders or
is checked is put down after that step until you mark it ready again. A render or QA failure with an unchanged script is
retried when `run` starts again, so fix its cause first
(`scripts/backend.py restart` for "out of memory" or "Generation failed").
Tell the user at once about anything you can't fix.

## Review and handover

The report (`work/jobs/<slug>/report.md`) lists what QA still
flags after a fresh take (or three rounds). Reword what a voice can't say (that part renders
and delivers again by itself). Leave names and near-misses for the user's
ears. It also names the lines whose take stops 0.9 s or more before the actor does: read those
against the original once the parts have rendered. A slow or halting line can end early and
still say everything, but some have dropped a "we" or a "perhaps" that gives the time back.

Follow [QA](qa.md) and [packaging](package.md) before handover.
Notify the user immediately if the backend cannot start, the source cannot be
split or prepared, disk space runs low or a block cannot be fixed. Send the
verified library path and timestamped listen list when done.
For rentals, finish the [local verification and teardown](../cloud/operations.md#deliver-and-tear-down).
