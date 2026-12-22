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
| Time subtitles for reading and check their speed | [reading.py](dubbing/subtitles/reading.py), `fit.py` |
| Assemble tracks and package the verified movie | [`assemble.py` and `deliver.py`](../docs/directing/package.md) |

`dub_anything.py new ... --auto-text` reads both caption styles and looks for
signs. For a supervised pause and resume, see the directing guide's
`DUB_PAUSE_FILE` instructions.

## Where to make changes

Keep public commands at the top of `scripts/`. Run them from the repository
root as before. Shared logic lives in the [dubbing package](dubbing/).
For example, `scripts/dub.py generate` calls [renderer.py](dubbing/rendering/renderer.py).
The renderer uses [planning.py](dubbing/rendering/planning.py) to decide what
to synthesize or reuse. [client.py](dubbing/rendering/client.py) handles
VoiceStudio task events and completion.

| Area | Where to start |
|---|---|
| Shared paths and files | [core.py](dubbing/core.py) locates jobs and takes. [fileops.py](dubbing/fileops.py) handles atomic writes, locks and hashes. |
| [Jobs](dubbing/jobs/) | [Commands](dubbing/jobs/commands.py), [script validation](dubbing/jobs/directed_script.py), [scheduler](dubbing/jobs/scheduler.py), [part progress](dubbing/jobs/progress.py), [fingerprints](dubbing/jobs/fingerprints.py) and [delivery](dubbing/jobs/delivery.py) |
| [Audio](dubbing/audio/) | [Drafts](dubbing/audio/draft.py), [window edges](dubbing/audio/edges.py), [ambience](dubbing/audio/ambience.py) and [Whisper compatibility](dubbing/audio/whisper_safe.py) |
| [Casting](dubbing/casting/) | [Speaker embeddings](dubbing/casting/embeddings.py), [voice identities and take IDs](dubbing/casting/voicecast.py), [references](dubbing/casting/references.py) and [registers](dubbing/casting/register.py) |
| [Rendering](dubbing/rendering/) | [Part preparation](dubbing/rendering/part_setup.py), [voice profiles](dubbing/rendering/voice_profiles.py), [pace](dubbing/rendering/pacing.py) and [generation receipts](dubbing/rendering/generation.py) |
| [QA](dubbing/qa/) | [Line checks](dubbing/qa/lineqa.py), [mix review](dubbing/qa/mix.py), [timing](dubbing/qa/take_timing.py), [observations](dubbing/qa/observations.py), [decisions](dubbing/qa/decisions.py) and [short-take trials](dubbing/qa/trials.py) |
| [Media](dubbing/media/) | [Cut planning](dubbing/media/split_points.py), [encoder selection](dubbing/media/video_encoding.py) and [packaging](dubbing/media/deliver.py) |
| [Languages](dubbing/languages/) and [subtitles](dubbing/subtitles/) | [Language pairs](dubbing/languages/__init__.py), [reading speed](dubbing/subtitles/reading.py), [styled text](dubbing/subtitles/ass.py), [captions](dubbing/subtitles/captions.py) and [sign tracking](dubbing/subtitles/sign_tracking.py) |
| [Runtime](dubbing/runtime/) | [Backend](dubbing/runtime/backend.py), [hardware selection](dubbing/runtime/gpu.py) and [GPU queue](dubbing/runtime/gpulock.py) |
| [Cloud](dubbing/cloud/) | [Offers](dubbing/cloud/cloud_offers.py), [resumable transfers](dubbing/cloud/transfer.py) and [job archives](dubbing/cloud/job_archive.py) |

Import the implementation directly, for example `from dubbing import core`
or `from dubbing.jobs import scheduler`. Keep the top-level package free of
third-party imports so cloud and setup tools can use standard Python.
When deploying code manually, include the full `scripts/dubbing/` tree
alongside the commands.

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

Tests follow the package layout under [tests/](../tests/). For one area, use
`python -m unittest discover -s tests/rendering`, substituting the relevant
directory. Cross-module workflow tests are in [integration/](../tests/integration/).

Install FFmpeg for the media tests. The cloud watchdog tests use Bash and the
transfer tests run a local shell with coreutils. On Windows, adding Git's
`usr\bin` to the test process's `PATH` enables those transfer tests.
[CI](../.github/workflows/ci.yml) runs on Windows and Linux.
