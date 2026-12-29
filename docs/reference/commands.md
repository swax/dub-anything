# Command reference

Run Python commands from the repository root with
[VoiceStudio's Python](../setup/environments.md) unless the tool has its own
environment. A slug identifies a job. A part name includes its number, such
as `sample-01`. See [job files](job-layout.md) and the
[manual walkthrough](../directing/manual.md) for paths and examples.

Use `python scripts/audio.py --help` to see the audio tools, then
`python scripts/audio.py draft --help` for a specific command. The same
pattern works for `cast.py`, `media.py`, `qa.py` and `cloud.py`.
See [updating older commands](../../scripts/README.md#updating-older-commands)
when adapting a saved invocation.

[Jobs](#jobs) · [Setup](#setup-and-cloud) · [Prep](#prep-and-transcription) · [Casting](#casting-and-references) · [Timing](#timing-and-rendering) · [QA](#review-and-qa) · [Delivery](#delivery) · [Experiments](#experiments)

## Jobs

| Command | Purpose |
|---|---|
| `scripts/dub_anything.py new <video> --director-model MODEL [--source ja --target en] [--voices actor]` | Copy the library input into a new job. Choose `actor`, `american`, `both` or `none` (subtitles only). |
| `scripts/dub_anything.py run <slug> [--watch]` | Prepare drafts, render ready parts, run QA and deliver unless held. Watch mode waits for new scripts. |
| `scripts/dub_anything.py status <slug>` | Inspect each part and the reason for any block or hold. |
| `scripts/dub_anything.py ready <slug> <NN> ...` | Mark directed parts ready. Use `qa.py check --ready` to run the timing checks first. |
| `scripts/dub_anything.py hold <slug> [--reason TEXT \| --release]` | Hold delivery during review or release the hold. Preparation and rendering continue. |
| `scripts/dub_anything.py verify <slug>` | [Audit takes, timing and exported mixes](../directing/qa.md#verify-the-rendered-parts) before assembly. |
| `scripts/dub_anything.py report <slug>` | Write and print `work/jobs/<slug>/report.md`. |
| `scripts/dub_anything.py cleanup <slug> [--delete]` | Review the [storage listing](../directing/package.md#7-storage-cleanup). Delete listed files only after verification and acceptance or explicit authorization. |

At [intake](../directing/README.md#intake), use `--voices-from` to reuse a cast and
`--whole` to preserve blocks. `--captions` and `--subtitles` select different OCR
styles. Add `--signs` for text in the picture or choose `--auto-text` for all three.
Use [`DUB_PAUSE_FILE`](../directing/README.md#watch-pause-and-hold) to pause and resume.

## Setup and cloud

| Command | Purpose |
|---|---|
| `scripts/setup.py [--init-only]` | Initialize the pinned VoiceStudio fork with standard Python. Omit `--init-only` to install its environment too. |
| `scripts/backend.py gpu` | Inspect the hardware and environment arguments for isolated tools. |
| `scripts/backend.py status\|start\|stop\|restart\|unload [--now]` | Look after the VoiceStudio backend that every job shares. `stop`, `restart` and `unload` wait for the GPU lock unless `--now` |
| `scripts/cloud.py offers` | Find suitable [rental hosts](../cloud/provisioning.md) and check location with standard Python. |
| `scripts/cloud_onstart.sh` | Start the watchdog at every boot on the rental. |
| `scripts/cloud_watchdog.sh [status]` | [Stop an unattended rental](../cloud/recovery.md) or report what the watchdog sees. |
| `scripts/cloud_setup.sh` | Install the [rented Linux environment](../cloud/provisioning.md#set-up-the-box) on the box. |
| `scripts/cloud.py rent <slug> <offer id> --max-price <dollars an hour> [--disk <GB>] [--setup [--eager-tts] [--american]]` | [Rent an offer](../cloud/provisioning.md#choose-and-rent) for a job, try the box out and start its setup |
| `scripts/cloud.py transfer send\|get <source> <destination> -F <ssh config>` | Copy a big file to or from a rented box in checked pieces. Run again, it resumes |
| `scripts/cloud.py sync <slug> [--folder <folder>] [--code] [--no-check] [--force]` | [Send a job's changed rows](../cloud/operations.md#direct-test-and-back-up-the-job) to its box, which checks those parts and marks them ready. `--code` brings the box's checkout along |
| `scripts/cloud.py on -F <ssh config> [--detach] <script> [<argument> ...]` | Run one of the repo's scripts on a rented box, its arguments passed as they are given |
| `scripts/cloud.py archive pack <slug>`, `install <slug> <tar> <sha256>` | Bring what a delivered job keeps home from a rented box, checked at both ends |
| `scripts/cloud.py home <slug> <library input>` | Bring a finished dub into the library under its final name, and its job home, checked against the box's receipt |
| `scripts/cloud.py box <slug> [--destroy [--unfinished]]` | Show a job's rented box and its cost so far, or destroy it once the film and the job's archive are home |

## Prep and transcription

| Command | Purpose |
|---|---|
| `scripts/media.py split <video>` | Cut a long video into ~N-minute parts at pauses in speech (frame-accurate) |
| `scripts/media.py cuts <video> <t> ...` | Hear and chart the mix around the cuts `media.py split --dry-run` proposes. `!` marks one inside a word |
| `scripts/dub.py prep <video> [--source ja\|en\|es\|fr\|ko\|zh --target ja\|en\|es\|yue] [--subtitles-only]` | Upload a part, separate its voices, transcribe and diarize → `<part>/segments.json` and a source-language `.srt`. `--subtitles-only`: the audio alone, no backend |
| `scripts/dub.py fork <part>.us` | Another voice of a prepped part, over the same media and stems (`dub_anything.py` does it for the American voice) |
| `scripts/audio.py separate <clip> ... [--restore]` | Separate prepped clips with Mel-Band Roformer. `dub.py prep` runs it; do it by hand for subtitles-only parts or another `--model` ([own environment](../setup/environments.md)) |
| `scripts/media.py subs <clip> [--open]` | Read burned-in closed captions (OCR) → `subs.json` (own environment). `--open`: a film's own subtitles for foreign-language speech |
| `scripts/media.py signs <clip> [--preview]` | Find text to translate in the picture, on the CPU → `signs.json` and a sheet per candidate (`signs <slug>`: every part not read yet). `--left` lists large text without a sign, `--preview` shows the script's signs in their frames, `--set <file>` merges signs into the script |
| `scripts/audio.py draft <name> ...` | Careful transcript snapped to real speech, with a speaker suggested per line → `draft.json` |
| `scripts/dub.py write <part> ... [--draft \| --export]` | Build `script.json` from [rows](script-format.md#a-script-as-rows) in `<part>/script.txt`. `--draft` prints the draft as [rows to translate](script-format.md#rows-that-answer-the-draft), `--export` turns a `script.json` into rows |
| `scripts/dub.py edit <slug> <list> [--folder <folder>]` | Change rows in several parts' `script.txt` from [one list](script-format.md#change-rows-in-several-parts): new words, windows or fields. Every edit is made or none |
| `scripts/audio.py words <clip> <t0> <t1> [<t0> <t1> ...]` | Careful re-listen of stretches of a clip's vocals, with word timings. Ask for every stretch in doubt at once: while a job renders, each call waits minutes for the GPU |
| `scripts/audio.py second <clip> [<t0>:<t1> ...] ... [--script]` | Two more recognisers over each line, on the CPU: flags lines where both disagree with Whisper → `second.json`. With `t0:t1`, what they hear in those stretches (own environment) |

## Casting and references

| Command | Purpose |
|---|---|
| `scripts/cast.py cluster <name> ...` | Group lines across parts by voice, so each character gets one voice |
| `scripts/cast.py voices spans\|add\|build\|fallbacks\|drop\|check\|sim\|score` | Build the [cast](../directing/prep-and-cast.md): find, add, check, compare and drop voices |
| `scripts/media.py frames <out.jpg> <video> <t>[:label] ...` \| `--shots` `[--crop x0,y0,x1,y1]` | Labelled frame grid: who is on screen at each line, or whose mouth moves in one area (`--crop`). `--shots`: a frame of every shot with the time it starts, a part at a glance |
| `scripts/cast.py audition <part> --lines 2 7 8` | [Audition a fallback](../directing/references.md#audition-the-fallback) on translated lines in a separate job, with each take's distance from the actor's usual pitch. |
| `scripts/cast.py register check [<part> ...] [--review N]` | [How closely the takes follow the actors' delivery](../directing/references.md#check-routing-and-pace), per character, and the N lines that differ most |

## Timing and rendering

| Command | Purpose |
|---|---|
| `scripts/audio.py edges <name> ... [--apply \| --outside]` | Find windows that cut the actor mid-sound and move the clear ones. `--outside`: where the original voice goes on past a window or speaks in no line or caption |
| `scripts/audio.py tails <name>` | How long each line's original voice rings on: flashback echo, PA announcements, big rooms |
| `scripts/qa.py check <name> ... [--ready] [--all] [--dry-run]` | Write a part's changed rows and run every pre-render check in one pass, printing only what needs a look. `--ready` marks a part with nothing to fix ready |
| `scripts/qa.py fit <name> [--voice american] [--read]` | Predict each line's length against its window and the actor's speech: `OVER?`, `risk`, `SHORT?`. A part to subtitle (or `--read`): each cue's reading speed |
| `scripts/dub.py generate <name> --match-level` | Render `script.json` in the chosen voice (per-line references and fill by default, or `"american"`), levelled against the original actors → MP4 + SRT |
| `scripts/audio.py convert --pairs <file>` | Convert takes to the actor's timbre (Chatterbox); `scripts/dub.py generate` runs it itself for the `"american"` voice |
| `scripts/audio.py ambience <part> [--scene]` | Compare a [background repair](../directing/ambience.md) with the original before rendering. |
| `scripts/audio.py room <part> ...` | List the windows whose background has lost the [sound of the room](../directing/package.md#room-tone), which assembly puts back. |
| `scripts/audio.py energy <part> [<t0> <t1>] [--step 0.05]` | Chart loudness by second, or loudness and pitch between two times in 50 ms steps with a list of where the voice sounds, to find a shout the VAD missed. |
| `scripts/audio.py pitch <part>` | Check median pitch per phrase against speaker labels. |

## Review and QA

| Command | Purpose |
|---|---|
| `scripts/qa.py lines <name> ... [--reroll]` | Transcribe each rendered line alone. Flags wrong words, flipped meanings and takes in somebody else's pitch; `--reroll` queues fresh takes |
| `scripts/qa.py transcribe <name> [--retry-missing] [--save]` | Transcribe the finished dub back and line it up with the script; `--save` keeps the hearings for `qa.py hearings` |
| `scripts/qa.py watch <slug> [--wait]` | Run `qa.py transcribe` on each part's finished mix as it becomes final, once per mix, beside the renders |
| `scripts/qa.py hearings <name> ... [--all] [--levels]` | The lines heard differently from the script, in the take and in the mix, side by side; `--levels` adds windows far louder or softer than the original. No model |
| `scripts/qa.py starts <part> ...` | Collect quiet openings for listening before cleanup. |
| `scripts/qa.py mix <video> <job-dir> --dub 0 --original 1` | [Compare dialogue levels](../directing/qa.md#compare-levels-in-the-finished-mix) in synchronized mixes. |
| `scripts/qa.py film <video> <job-dir>` | [Check a finished film's sound](../directing/qa.md#check-the-finished-film): sync, gaps and clicks at the joins, silence and clipping. The runner does this after packaging. No model |
| `scripts/media.py clip <video> <start> <end> <out> [--audio 1 --then 0]` | [Watch a short scene](../directing/qa.md#listening-with-the-picture) with one or two tracks in sequence. |
| `scripts/media.py preview make\|serve` | Build a [switchable review player](../directing/qa.md#review-on-another-device) and optionally share selected clips through ngrok. |

## Delivery

| Command | Purpose |
|---|---|
| `scripts/media.py assemble <stem> [--voice american] [--parts 1-4] [--subtitles]` | Join parts: dub and original audio, soft subtitles in both languages, sidecar files. A part without lines keeps its original audio. `--subtitles`: the subtitle files alone |
| `scripts/media.py deliver <working source> actor=<mp4> [american=<mp4>] [--source en --target ja]` | Package and verify the working copy as `<name> (dubbed).mkv`. For a subtitle job, `--subtitles <stem>.subtitled.mkv` produces `<name> (subtitled).mkv` and an SRT beside it. |
| `scripts/media.py mend <film> <job-dir> [--out <copy>]` | [Mend the gaps and clicks where parts meet](../directing/package.md#where-parts-meet) in a delivered film. Without `--out` it only lists them |

[Packaging](../directing/package.md#library-filenames) covers verification and
the rules for publishing `<title> (dubbed).mkv` in the library.

## Experiments

| Command | Purpose |
|---|---|
| `eval/timing.py`, `eval/score.py` | Compare renders of the same part (A/B variants): timing against the actor; delivery, likeness, quality and accent. See [research](../research/README.md) |
