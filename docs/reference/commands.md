# Command reference

Run Python commands from the repository root with
[VoiceStudio's Python](../setup/environments.md) unless the tool has its own
environment. A slug identifies a job. A part name includes its number, such
as `sample-01`. See [job files](job-layout.md) and the
[manual walkthrough](../directing/manual.md) for paths and examples.

[Jobs](#jobs) · [Setup](#setup-and-cloud) · [Prep](#prep-and-transcription) · [Casting](#casting-and-references) · [Timing](#timing-and-rendering) · [QA](#review-and-qa) · [Delivery](#delivery) · [Experiments](#experiments)

## Jobs

| Command | Purpose |
|---|---|
| `scripts/dub_anything.py new <video> --director-model MODEL [--source ja --target en] [--voices actor]` | Copy the library input into a new job. Choose `actor`, `american`, `both` or `none` (subtitles only). |
| `scripts/dub_anything.py run <slug> [--watch]` | Prepare drafts, render ready parts, run QA and deliver unless held. Watch mode waits for new scripts. |
| `scripts/dub_anything.py status <slug>` | Inspect each part and the reason for any block or hold. |
| `scripts/dub_anything.py ready <slug> <NN> ...` | Mark directed parts ready. Use `check.py --ready` to run the timing checks first. |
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
| `scripts/gpu.py` | Inspect the hardware and environment arguments for isolated tools. |
| `scripts/backend.py status\|start\|stop\|restart\|unload [--now]` | Keep the VoiceStudio backend running, detached from the agent's shell. Every job shares it: `stop`, `restart` and `unload` wait for the GPU lock unless `--now` |
| `scripts/cloud_offers.py` | Find suitable [rental hosts](../cloud/provisioning.md) and check location with standard Python. |
| `scripts/cloud_onstart.sh` | Start the watchdog at every boot on the rental. |
| `scripts/cloud_watchdog.sh [status]` | [Stop an unattended rental](../cloud/recovery.md) or report what the watchdog sees. |
| `scripts/cloud_setup.sh` | Install the [rented Linux environment](../cloud/provisioning.md#set-up-the-box) on the box. |
| `scripts/transfer.py send\|get <source> <destination> -F <ssh config>` | Copy a big file to or from a rented box in checked pieces over several connections; resumes, never replaces a file |
| `scripts/job_archive.py pack <slug>`, `install <slug> <tar> <sha256>` | Bring what a delivered job keeps home from a rented box, checked at both ends |

## Prep and transcription

| Command | Purpose |
|---|---|
| `scripts/split.py <video>` | Cut a long video into ~N-minute parts at pauses in speech (frame-accurate) |
| `scripts/cuts.py <video> <t> ...` | Review the cuts `split.py --dry-run` proposes: the words heard around each, the mix's level in 100 ms steps, the quietest moment nearby, a `!` on a cut inside a word |
| `scripts/dub.py prep <video> [--source ja\|en\|es\|ko\|zh --target ja\|en\|es\|yue] [--subtitles-only]` | Upload (VoiceStudio doesn't separate it), separate the voices with `separate.py`, attach the stems to the job, transcribe, diarize → `<part>/segments.json` (with the language pair), source-language `.srt`; `--subtitles-only`: the audio alone, no backend |
| `scripts/dub.py fork <part>.us` | Another voice of a prepped part: a VoiceStudio job over the same hard-linked media and stems, nothing uploaded or separated again (`dub_anything.py` does it for the American voice) |
| `scripts/separate.py <clip> ... [--restore]` | Separate prepped clips with Mel-Band Roformer, which leaves far less music in the vocals than htdemucs. `dub.py prep` runs it; run it by hand for subtitles-only parts, parts prepped before that, or another `--model` (own environment; see [environments](../setup/environments.md)) |
| `scripts/subs.py <clip> [--open]` | Read burned-in closed captions (OCR) → `subs.json`: exact words, speaker names, colours, off-screen marks; song lyrics become bare ♪ markers (own environment). `--open`: a film's own subtitles for foreign-language speech |
| `scripts/signs.py <clip> [--preview]` | Text in the picture to translate (signs, diagrams, title cards, pages): candidates with times and boxes → `signs.json`, a sheet per candidate and shot thumbnails (subs.py's environment); `--preview` draws the script's signs into their frames; `--set <file>` merges a file's signs into the script and leaves its lines alone |
| `scripts/draft.py <name> ...` | Careful transcript snapped to real speech, missed lines recovered, speaker suggested per line, English speech found, long hallucinations re-transcribed, captions shown under each phrase → `draft.json` |
| `scripts/asr_words.py <clip> <t0> <t1> [<t0> <t1> ...]` | Careful re-listen of stretches of a clip's vocals (more clips, each with its pairs, may follow), with word timings and speech spans, in one turn on the GPU: while a job renders, each call waits minutes for the lock, so ask for every stretch in doubt at once (also takes a wav; `--lang en` for English speech) |
| `scripts/second.py <clip> ... [--script]` | Two more recognisers over each line (ReazonSpeech and SenseVoice for Japanese, Parakeet and SenseVoice for English, Parakeet v3 and Canary for Spanish, the Korean Zipformer and SenseVoice for Korean, Zipformer CTC and SenseVoice for Chinese): flags lines where both disagree with Whisper (own environment) |

## Casting and references

| Command | Purpose |
|---|---|
| `scripts/cast.py <name> ...` | Group lines across parts by voice, so each character gets one voice |
| `scripts/voices.py spans\|add\|check\|sim\|score` | Build the cast: speech spans around candidate clips, add a voice (locked, for parallel directors), transcribe a reference clip by clip, compare references, score any stretch against the cast |
| `scripts/frames.py <out.jpg> <video> <t>[:label] ...` | Labelled frame grid: who is on screen at each line |
| `scripts/neutral_refs.py <voice> <part> ... --out REPORT.json` | Rank conversational [fallback candidates](../directing/references.md) near four seconds. Check the speaker and source by ear. |
| `scripts/audition.py <part> --lines 2 7 8` | [Audition a fallback](../directing/references.md#audition-the-fallback) on translated lines in a separate job. |
| `scripts/register.py report\|build\|route\|check\|drop` | Optional calm or raised reference for a character's lines that can't use their own original |

## Timing and rendering

| Command | Purpose |
|---|---|
| `scripts/edges.py <name> ... [--apply \| --outside]` | Find windows that cut the actor mid-sound and move the clear ones; move touching windows onto the dip between the voices. `--outside`: list where the original voice goes on past a window, over a film's finished parts |
| `scripts/tails.py <name>` | How long each line's original voice rings on: flashback echo, PA announcements, big rooms |
| `scripts/check.py <name> ... [--ready] [--all] [--dry-run]` | The pre-render checks in one pass (structure, `edges.py --apply`, `tails.py`, `fit.py` in each of the job's voices), only what needs a look printed; `--ready` marks a part with nothing to fix ready |
| `scripts/fit.py <name> [--voice american] [--read]` | Each line's length against its window and the actor's speech, predicted before rendering with OmniVoice's own length rule (or IndexTTS's, for the `"american"` voice): `OVER?`, `risk`, `SHORT?`. A part to subtitle (or `--read`): each cue's reading speed, `FAST`, `LONG`, `SPLIT?` |
| `scripts/dub.py generate <name> --match-level` | Render `script.json` in the chosen voice (per-line references and fill by default, or `"american"`), levelled against the original actors → MP4 + SRT |
| `scripts/vc.py --pairs <file>` | Convert takes to the actor's timbre (Chatterbox); `scripts/dub.py generate` runs it itself for the `"american"` voice |
| `scripts/ambience.py <part> [--scene]` | Compare a [background repair](../directing/ambience.md) with the original before rendering. |
| `onsets.py`, `energy.py`, `pitch.py`, `contour.py` | Onset, loudness and pitch checks (the last two need librosa). `energy.py <part> <t0> <t1>` charts a stretch of the vocals in 50 ms steps: where a shout the VAD missed starts and ends |

## Review and QA

| Command | Purpose |
|---|---|
| `scripts/lineqa.py <name> ... [--reroll]` | Transcribe each rendered line alone (Japanese compared by its reading in kana, Spanish without accents); flag leaked, dropped or garbled words and flipped meanings; queue fresh takes |
| `scripts/qa.py <name> [--retry-missing] [--save]` | Transcribe the finished dub back and line it up with the script; `--save` keeps the hearings for `hearings.py` |
| `scripts/mix_watch.py <slug> [--wait]` | Run `qa.py` on each part's finished mix as it becomes final, once per mix, beside the renders |
| `scripts/hearings.py <name> ... [--all] [--levels]` | The lines heard differently from the script, in the take and in the mix, side by side; `--levels` adds windows far louder or softer than the original. No model |
| `scripts/take_starts.py <part> ...` | Collect quiet openings for listening before cleanup. |
| `scripts/mix_review.py <video> <job-dir> --dub 0 --original 1` | [Compare dialogue levels](../directing/qa.md#compare-levels-in-the-finished-mix) in synchronized mixes. |
| `scripts/review_clip.py <video> <start> <end> <out> [--audio 1 --then 0]` | [Watch a short scene](../directing/qa.md#listening-with-the-picture) with one or two tracks in sequence. |
| `scripts/preview.py make\|serve` | Build a [switchable review player](../directing/qa.md#review-on-another-device) and optionally share selected clips through ngrok. |

## Delivery

| Command | Purpose |
|---|---|
| `scripts/assemble.py <stem> [--voice american] [--parts 1-4] [--subtitles]` | Join parts: dub + original audio tracks, soft subtitles in both languages, sidecar SRTs (and styled ASS with the signs); a part without lines keeps its original audio. `--subtitles`: the subtitle files alone |
| `scripts/deliver.py <working source> actor=<mp4> [american=<mp4>] [--source en --target ja]` | Package and verify the working copy as `<name> (dubbed).mkv`. For a subtitle job, `--subtitles <stem>.subtitled.mkv` produces `<name> (subtitled).mkv` and an SRT beside it. |

[Packaging](../directing/package.md) describes verification and how the runner publishes
the working result to the library under the original basename.

## Experiments

| Command | Purpose |
|---|---|
| `scripts/shorttakes.py <name> --lines 1,3 [--candidates 3]` | Opt-in actor/OmniVoice candidates on an unready, fully rendered part; retain audio/settings/evidence, measure actual timing and transcription, install only with explicit `--apply` |
| `scripts/qa_triage.py enroll\|hear\|report` | [Observe QA decisions](../plans/qa-triage-pilot.md) on a frozen sample without changing production takes. |
| `eval/timing.py`, `eval/score.py` | Compare renders of the same part (A/B variants): timing against the actor; delivery, likeness, quality and accent. See [research](../research/README.md) |
