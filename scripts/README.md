# Working on the scripts

Use the [command reference](../docs/reference/commands.md) to run a tool and the
[directing guide](../docs/directing/README.md) for the order of operations.
The [agent instructions](../AGENTS.md) cover editorial decisions and handover.
Run commands from the repository root with [VoiceStudio's Python](../docs/setup/environments.md).

## Where to make changes

Keep public commands at the top of `scripts/`. Run them from the repository
root as before. Shared logic lives in the [dubbing package](dubbing/).
For example, `scripts/dub.py generate` calls [renderer.py](dubbing/rendering/renderer.py).
The renderer uses [planning.py](dubbing/rendering/planning.py) to decide what
to synthesize or reuse. [client.py](dubbing/rendering/client.py) handles
VoiceStudio task events and completion.

Keep command-line paths stable. Put reusable logic in its workflow package.
For example, [check.py](check.py) enters [qa/check.py](dubbing/qa/check.py),
which calls [qa/fit.py](dubbing/qa/fit.py) and [audio/tails.py](dubbing/audio/tails.py)
directly. Import package modules from other tools and tests. Keep assets with
their consumers, such as the [player template](dubbing/media/preview.html).

| Area | Where to start |
|---|---|
| Shared paths and files | [core.py](dubbing/core.py) locates jobs and takes. [fileops.py](dubbing/fileops.py) handles atomic writes, locks and hashes. |
| [Jobs](dubbing/jobs/) | [Commands](dubbing/jobs/commands.py), [script validation](dubbing/jobs/directed_script.py), [scheduler](dubbing/jobs/scheduler.py), [part progress](dubbing/jobs/progress.py), [fingerprints](dubbing/jobs/fingerprints.py) and [delivery](dubbing/jobs/delivery.py) |
| [Audio](dubbing/audio/) | [Drafts](dubbing/audio/draft.py), [window edges](dubbing/audio/edges.py), [second opinions](dubbing/audio/second.py), [ambience](dubbing/audio/ambience.py) and [Whisper compatibility](dubbing/audio/whisper_safe.py) |
| [Casting](dubbing/casting/) | [Speaker embeddings](dubbing/casting/embeddings.py), [voice identities and take IDs](dubbing/casting/voicecast.py), [fallback candidates](dubbing/casting/neutral_refs.py), [references](dubbing/casting/references.py) and [registers](dubbing/casting/register.py) |
| [Rendering](dubbing/rendering/) | [Part preparation](dubbing/rendering/part_setup.py), [voice profiles](dubbing/rendering/voice_profiles.py), [pace](dubbing/rendering/pacing.py) and [generation receipts](dubbing/rendering/generation.py) |
| [QA](dubbing/qa/) | [Line checks](dubbing/qa/lineqa.py), [mix review](dubbing/qa/mix_review.py), [hearings](dubbing/qa/hearings.py), [timing](dubbing/qa/take_timing.py), [observations](dubbing/qa/observations.py), [decisions](dubbing/qa/decisions.py) and [short-take trials](dubbing/qa/trials.py) |
| [Media](dubbing/media/) | [Cut planning](dubbing/media/split_points.py), [encoder selection](dubbing/media/video_encoding.py), [assembly](dubbing/media/assemble.py), [previews](dubbing/media/preview.py), [clips](dubbing/media/review_clip.py) and [packaging](dubbing/media/deliver.py) |
| [Languages](dubbing/languages/) and [subtitles](dubbing/subtitles/) | [Language pairs](dubbing/languages/__init__.py), [reading speed](dubbing/subtitles/reading.py), [styled text](dubbing/subtitles/ass.py), [captions](dubbing/subtitles/captions.py), [signs](dubbing/subtitles/signs.py) and [sign tracking](dubbing/subtitles/sign_tracking.py) |
| [Runtime](dubbing/runtime/) | [Backend](dubbing/runtime/backend.py), [hardware selection](dubbing/runtime/gpu.py) and [GPU queue](dubbing/runtime/gpulock.py) |
| [Cloud](dubbing/cloud/) | [Offers](dubbing/cloud/cloud_offers.py), [resumable transfers](dubbing/cloud/transfer.py) and [job archives](dubbing/cloud/job_archive.py) |

Import the implementation directly, for example `from dubbing import core`
or `from dubbing.jobs import scheduler`. Keep the top-level package free of
third-party imports so cloud and setup tools can use standard Python.
When deploying code manually, include the full `scripts/dubbing/` tree
alongside the commands.

Whisper tools import `WhisperModel` from `scripts/dubbing/audio/whisper_safe.py`. Keep that
wrapper when adding a transcription tool: a trailing window with fewer than two
mel frames can crash older CTranslate2 builds during word alignment. The wrapper
omits timings for that unusable window and leaves ordinary word timings alone,
without changing the machine's CUDA/cuDNN dependencies.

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
