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
| `scripts/backend.py status\|start\|stop\|restart\|unload [--now]` | Keep the VoiceStudio backend running, detached from the agent's shell. Every job shares it: `stop`, `restart` and `unload` wait for the GPU lock unless `--now` |
| `scripts/cloud.py offers` | Find suitable [rental hosts](../cloud/provisioning.md) and check location with standard Python. |
| `scripts/cloud_onstart.sh` | Start the watchdog at every boot on the rental. |
| `scripts/cloud_watchdog.sh [status]` | [Stop an unattended rental](../cloud/recovery.md) or report what the watchdog sees. |
| `scripts/cloud_setup.sh` | Install the [rented Linux environment](../cloud/provisioning.md#set-up-the-box) on the box. |
| `scripts/cloud.py rent <slug> <offer id> --max-price <dollars an hour> [--disk <GB>] [--setup [--eager-tts] [--american]]` | Rent that offer for a job with its label and watchdog, write its SSH config, try the box out and start its setup |
| `scripts/cloud.py transfer send\|get <source> <destination> -F <ssh config>` | Copy a big file to or from a rented box in checked pieces over several connections; resumes, never replaces a file |
| `scripts/cloud.py sync <slug> -F <ssh config> [--folder <folder>] [--code] [--no-check] [--force]` | Send a job's changed `cast.txt`, `say.txt` and `script.txt` files from `work/cloud/jobs/<slug>/` to a rented box, have it check those parts and mark them ready, and print its report. `--code`: bring the box's checkout to this one's commit first |
| `scripts/cloud.py on -F <ssh config> [--detach] <script> [<argument> ...]` | Run one of the repo's scripts on a rented box, its arguments passed as they are given |
| `scripts/cloud.py archive pack <slug>`, `install <slug> <tar> <sha256>` | Bring what a delivered job keeps home from a rented box, checked at both ends |
| `scripts/cloud.py home <slug> <library input> -F <ssh config>` | Bring a finished dub into the library under its final name, and its job home, checked against the box's receipt |
| `scripts/cloud.py box <slug> [--destroy [--unfinished]]` | Show a job's rented box and its cost so far, or destroy it once the film and the job's archive are home |

## Prep and transcription

| Command | Purpose |
|---|---|
| `scripts/media.py split <video>` | Cut a long video into ~N-minute parts at pauses in speech (frame-accurate) |
| `scripts/media.py cuts <video> <t> ...` | Review the cuts `media.py split --dry-run` proposes: the words heard around each, the mix's level in 100 ms steps, the quietest moment nearby, a `!` on a cut inside a word |
| `scripts/dub.py prep <video> [--source ja\|en\|es\|fr\|ko\|zh --target ja\|en\|es\|yue] [--subtitles-only]` | Upload (VoiceStudio doesn't separate it), separate the voices with `audio.py separate`, attach the stems to the job, transcribe, diarize → `<part>/segments.json` (with the language pair), source-language `.srt`; `--subtitles-only`: the audio alone, no backend |
| `scripts/dub.py fork <part>.us` | Another voice of a prepped part: a VoiceStudio job over the same hard-linked media and stems, nothing uploaded or separated again (`dub_anything.py` does it for the American voice) |
| `scripts/audio.py separate <clip> ... [--restore]` | Separate prepped clips with Mel-Band Roformer, which leaves far less music in the vocals than htdemucs. `dub.py prep` runs it; run it by hand for subtitles-only parts, parts prepped before that, or another `--model` (own environment; see [environments](../setup/environments.md)) |
| `scripts/media.py subs <clip> [--open]` | Read burned-in closed captions (OCR) → `subs.json`: exact words, speaker names, colours, off-screen marks; song lyrics become bare ♪ markers (own environment). `--open`: a film's own subtitles for foreign-language speech |
| `scripts/media.py signs <clip> [--preview]` | Find text to translate in the picture, on the CPU (`signs <slug>`: in every part of a job not read yet). Writes `signs.json` with times and boxes, plus a sheet per candidate and shot thumbnails. Use `--left` to list its large text where the script has no sign (`signs <slug> --left`: the whole job), `--preview` to check the signs in their frames or `--set <file>` to merge signs into the script while keeping its dialogue. |
| `scripts/audio.py draft <name> ...` | Careful transcript snapped to real speech, missed lines recovered, speaker suggested per line, English speech found, long hallucinations re-transcribed, captions shown under each phrase → `draft.json` |
| `scripts/dub.py write <part> ... [--draft \| --export]` | Build `script.json` from `<part>/script.txt`, [a row a line](script-format.md#a-script-as-rows), or [a start and the translation](script-format.md#rows-that-answer-the-draft) for a line the draft got right. `--draft` prints the draft as rows to translate, with how much English fits each line, the second recognisers' hearings, the pauses inside a line, the shots it is seen in and the speech no line holds; `--export` turns a `script.json` into rows |
| `scripts/dub.py edit <slug> <list> [--folder <folder>]` | Change rows in several parts' `script.txt` from [one list](script-format.md#change-rows-in-several-parts): new words, windows or fields. Every edit is made or none |
| `scripts/audio.py words <clip> <t0> <t1> [<t0> <t1> ...]` | Careful re-listen of stretches of a clip's vocals (more clips, each with its pairs, may follow), with word timings and speech spans, in one turn on the GPU: while a job renders, each call waits minutes for the lock, so ask for every stretch in doubt at once (also takes a wav; `--lang en` for English speech) |
| `scripts/audio.py second <clip> [<t0>:<t1> ...] ... [--script]` | Two more recognisers over each line (ReazonSpeech and SenseVoice for Japanese, Parakeet and SenseVoice for English, Parakeet v3 and Canary for Spanish and French, the Korean Zipformer and SenseVoice for Korean, Zipformer CTC and SenseVoice for Chinese): flags lines where both disagree with Whisper; what they heard in every draft line → `second.json`. With `t0:t1` stretches after a clip, what they hear there instead (own environment) |

## Casting and references

| Command | Purpose |
|---|---|
| `scripts/cast.py cluster <name> ...` | Group lines across parts by voice, so each character gets one voice |
| `scripts/cast.py voices spans\|add\|build\|fallbacks\|drop\|check\|sim\|score` | Build the cast: speech spans around candidate clips, add a voice (locked, for parallel directors) or every voice a text file lists, find a voice's own lines that would make its fallback, drop candidates no script uses, transcribe a reference clip by clip, compare references, score any stretch against the cast |
| `scripts/media.py frames <out.jpg> <video> <t>[:label] ...` \| `--shots` `[--crop x0,y0,x1,y1]` | Labelled frame grid: who is on screen at each line, or whose mouth moves in one area (`--crop`). `--shots`: a frame of every shot with the time it starts, a part at a glance |
| `scripts/cast.py neutral <voice> <part> ... --out REPORT.json` | Rank conversational [fallback candidates](../directing/references.md) near four seconds. Check the speaker and source by ear. |
| `scripts/cast.py audition <part> --lines 2 7 8` | [Audition a fallback](../directing/references.md#audition-the-fallback) on translated lines in a separate job, with each take's distance from the actor's usual pitch. |
| `scripts/cast.py register report\|build\|route\|check\|drop` | Optional calm or raised reference for a character's lines that can't use their own original |

## Timing and rendering

| Command | Purpose |
|---|---|
| `scripts/audio.py edges <name> ... [--apply \| --outside]` | Find windows that cut the actor mid-sound and move the clear ones; note those that open well before the voice; move touching windows onto the dip between the voices. `--outside`: list where the original voice goes on past a window and where it speaks in no line or caption, over a film's finished parts |
| `scripts/audio.py tails <name>` | How long each line's original voice rings on: flashback echo, PA announcements, big rooms |
| `scripts/qa.py check <name> ... [--ready] [--all] [--dry-run]` | Write a part's changed rows, then the pre-render checks in one pass (structure, `audio.py edges --apply`, `audio.py tails`, speech in no line or caption, `qa.py fit` in each of the job's voices), only what needs a look printed; `--ready` marks a part with nothing to fix ready |
| `scripts/qa.py fit <name> [--voice american] [--read]` | Each line's length against its window and the actor's speech, predicted before rendering with OmniVoice's own length rule (or IndexTTS's, for the `"american"` voice): `OVER?`, `risk`, `SHORT?`. A part to subtitle (or `--read`): each cue's reading speed, `FAST`, `LONG`, `SPLIT?` |
| `scripts/dub.py generate <name> --match-level` | Render `script.json` in the chosen voice (per-line references and fill by default, or `"american"`), levelled against the original actors → MP4 + SRT |
| `scripts/audio.py convert --pairs <file>` | Convert takes to the actor's timbre (Chatterbox); `scripts/dub.py generate` runs it itself for the `"american"` voice |
| `scripts/audio.py ambience <part> [--scene]` | Compare a [background repair](../directing/ambience.md) with the original before rendering. |
| `scripts/audio.py room <part> ...` | List the windows whose background has lost the [sound of the room](../directing/package.md#room-tone), which assembly puts back. |
| `scripts/audio.py onsets <part> [<t0>:<t1> ...]` | Compare script windows with the start and end of speech in the separated vocals, or list where the voice sounds between the given times. |
| `scripts/audio.py energy <part> [<t0> <t1>] [--step 0.05]` | Chart loudness by second or inspect a stretch in 50 ms steps to find a shout the VAD missed. |
| `scripts/audio.py pitch <part>` | Check median pitch per phrase against speaker labels. |
| `scripts/audio.py contour <part> <start> <end>` | Inspect changes in pitch and loudness during a passage. |

## Review and QA

| Command | Purpose |
|---|---|
| `scripts/qa.py lines <name> ... [--reroll]` | Transcribe each rendered line alone (Japanese compared by its reading in kana, Spanish without accents); flag leaked, dropped or garbled words, flipped meanings and takes in somebody else's pitch; queue fresh takes |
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
| `scripts/media.py assemble <stem> [--voice american] [--parts 1-4] [--subtitles]` | Join parts: dub + original audio tracks, soft subtitles in both languages, sidecar SRTs (and styled ASS with the signs); a part without lines keeps its original audio. `--subtitles`: the subtitle files alone |
| `scripts/media.py deliver <working source> actor=<mp4> [american=<mp4>] [--source en --target ja]` | Package and verify the working copy as `<name> (dubbed).mkv`. For a subtitle job, `--subtitles <stem>.subtitled.mkv` produces `<name> (subtitled).mkv` and an SRT beside it. |
| `scripts/media.py mend <film> <job-dir> [--out <copy>]` | [Mend the gaps and clicks where parts meet](../directing/package.md#where-parts-meet) in a delivered film. Without `--out` it only lists them |

[Packaging](../directing/package.md#library-filenames) covers verification and
the rules for publishing `<title> (dubbed).mkv` in the library.

## Experiments

| Command | Purpose |
|---|---|
| `scripts/qa.py shorttakes <name> --lines 1,3 [--candidates 3]` | Opt-in actor/OmniVoice candidates on an unready, fully rendered part; retain audio/settings/evidence, measure actual timing and transcription, install only with explicit `--apply` |
| `scripts/qa.py triage enroll\|hear\|report` | [Observe QA decisions](../plans/qa-triage-pilot.md) on a frozen sample without changing production takes. |
| `eval/timing.py`, `eval/score.py` | Compare renders of the same part (A/B variants): timing against the actor; delivery, likeness, quality and accent. See [research](../research/README.md) |
