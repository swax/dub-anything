# Script entry points

For a dub, start with [AGENTS.md](../AGENTS.md) and
[docs/directing.md](../docs/directing.md). Run scripts from the repository root
with VoiceStudio's Python. The agent directs the job and handles failures as
the tools produce evidence and render each part.

| Task | Entry point |
|---|---|
| Initialize the pinned VoiceStudio fork and its Python environment | `scripts/setup.py` (`--init-only` for sources alone) |
| Choose a box to rent: the offers that fit, with where each host really is | `scripts/cloud_offers.py` (any Python, no environment needed) |
| Set up a rented Linux GPU box ([docs/cloud.md](../docs/cloud.md)) | `scripts/cloud_setup.sh`, run on the box |
| Stop a rented box left alone (`status` shows what it sees) | `scripts/cloud_watchdog.sh`, run on the box; `scripts/cloud_onstart.sh` starts it at each boot |
| Create, run, inspect, and finish a dub (or subtitles: `--voices none`) | `scripts/dub_anything.py` |
| Transfer a file in resumable pieces or bring a finished job home | [`transfer.py` and `job_archive.py`](../docs/cloud.md) |
| Start or inspect the voice backend | `scripts/backend.py` |
| Review a long video's cuts before its parts are encoded | `split.py --dry-run`, then `cuts.py` on the cut times |
| Cast voices and inspect speakers | `voices.py`, `cast.py`, `frames.py` |
| Inspect a speaker's pitch, loudness and speech boundaries | `pitch.py`, `contour.py`, `energy.py`, `onsets.py` |
| Hear actor references on translated lines in a separate job | [`audition.py`](../docs/directing/render.md#audition-the-fallback) |
| Compare and restore reviewed background sounds during speech | [`ambience.py`](../docs/directing/render.md#restore-background-sound) |
| Verify checked takes, timing and exported mixes before assembly | [`dub_anything.py verify`](../docs/directing/qa.md#verify-the-rendered-parts) |
| Hear each finished mix and compare its transcript with isolated takes | [`mix_watch.py` and `hearings.py`](../docs/directing/qa.md) |
| Collect quiet openings for listening | `take_starts.py` |
| Build a switchable review player and optionally share it through ngrok | [`preview.py`](../docs/directing/qa.md#review-on-another-device) |
| Watch a short scene with one or two audio tracks in sequence | [`review_clip.py`](../docs/directing/qa.md#listening-with-the-picture) |
| Compare original and dubbed levels in dialogue windows | [`mix_review.py`](../docs/directing/qa.md#compare-levels-in-the-finished-mix) |
| Read speech and on-screen text | `asr_words.py`, `subs.py`, `signs.py`, `second.py` |
| Check a directed part before it renders, in one pass | `check.py` (`edges.py`, `tails.py` and `fit.py`, with only the flags printed; `--ready` marks it ready) |
| Fit dialogue windows and check takes | `edges.py`, `tails.py`, `fit.py`, `qa.py`, `lineqa.py` |
| Time subtitles for reading and check their speed | `subtitles.py` (shared), `fit.py` |
| Assemble tracks and package the verified movie | [`assemble.py` and `deliver.py`](../docs/directing/package.md) |

`dub_anything.py new ... --auto-text` reads both caption styles and looks for
signs. For a supervised pause and resume, see the directing guide's
`DUB_PAUSE_FILE` instructions.

## Where to make changes

The runner in [dub_anything.py](dub_anything.py) schedules work, tracks each
part through QA and records the outcome in `job.json`. [dub.py](dub.py)
prepares and renders a single part through VoiceStudio. Keep reusable logic
in the modules below so individual tools can use it without starting the runner.

| Responsibility | Modules |
|---|---|
| Job layout, working files, language pair and shared JSON | [core.py](core.py) |
| Atomic writes, locks, file hashes and take cache keys | [fileops.py](fileops.py), standard library only |
| Delivery to the library and cleanup after verification | [job_storage.py](job_storage.py) |
| Cut planning and FFmpeg encoder selection | [split_points.py](split_points.py), [video_encoding.py](video_encoding.py) |
| Script validation, voice variants and ready marks | [directed_script.py](directed_script.py) |
| Cast, take IDs and per-line reference selection | [voicecast.py](voicecast.py), [references.py](references.py) |
| Speech length, fit prediction and physical checks for QA | [lengths.py](lengths.py), [take_timing.py](take_timing.py) |
| Child render receipts and recovery for selected takes | [generation.py](generation.py) |
| GPU queue, hardware settings and Whisper compatibility | [gpulock.py](gpulock.py), [gpu.py](gpu.py), [whisper_safe.py](whisper_safe.py) |
| Language pairs, normalization, comparison and text layout | [languages/](languages/), [subtitles.py](subtitles.py), [ass.py](ass.py) |

Keep take IDs and file fingerprints stable across tools. A changed ID can
invalidate an existing render. Resolve a voice profile once per render pass
so the next pass picks up cast edits and backend restarts.

The runner reads each tool's `core.report_result(...)` fields, including
`no_speech`, `overflow`, `parts` and `output`. Keep these fields stable when
changing log messages. Use `core.save_json` for shared files and `core.update_json`
when another writer may have edited the document since the last read.

## Checks

From the repository root, run `uvx ruff format --check`, `uvx ruff check`
and `python -m unittest discover -s tests` with VoiceStudio's Python.
[tests/requirements.txt](../tests/requirements.txt) also shows how to run
the suite without VoiceStudio. No GPU, backend or downloaded models are required.

Install FFmpeg for the media tests. The cloud watchdog tests use Bash and the
transfer tests run a local shell with coreutils. On Windows, adding Git's
`usr\bin` to the test process's `PATH` enables those transfer tests.
[CI](../.github/workflows/ci.yml) runs on Windows and Linux.
