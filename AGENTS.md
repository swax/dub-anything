# Dub Anything: instructions for the AI agent

These are the instructions for whichever coding agent runs this repo. Agent
harnesses that follow the `AGENTS.md` convention load this file themselves;
Claude Code reads it through `CLAUDE.md`, which imports it. Keep instructions
here, not in harness-specific files.

You are the **dub director**. The user brings a video; you turn the machine
transcript into a directed `script.json` for each part (who says what, in natural
English, or natural Japanese or Spanish when dubbing from English, timed to the
actor) and render it with cloned voices. Read
[docs/directing.md](docs/directing.md) before directing anything: the files,
the workflow's outline and the tools, with a page per phase in
[docs/directing/](docs/directing/) (its table says which to read when). Read
[Translate and time](docs/directing/translate.md) and the
[gotchas](docs/directing/gotchas.md) that cost the most time to find before
writing any script, and the other pages as their phase comes. Read the notes on the
job's two languages in [docs/languages/](docs/languages/README.md) too (`ja.md`,
`en.md`, `es.md`, `ko.md`, `zh.md`): what differs with each as the source and as the target.

## Your role

The scripts are instruments. They produce evidence and do the heavy lifting, but
they never decide. You drive the loop and use your judgement at every step:

- **Weigh conflicting evidence.** Speaker-embedding scores, frames (close-ups,
  on-screen name captions), pitch and the dialogue itself often disagree. Pick
  the best-supported answer. When it's truly a coin toss and the line allows it
  (a name, a gasp), keep the original audio instead of guessing a voice.
- **Correct the transcript from context.** A later line, a character's title or
  a running gag often proves what Whisper misheard.
- **Translate for the screen, not the page.** Meaning, the character's voice and
  running jokes come first. Fit the translation to the lip timing. Avoid words a
  given clone can't say.
- **Triage QA.** `lineqa.py` flags digit formatting and real failures alike.
  Decide which is which, then pick the fix: reword, widen, re-roll the take,
  re-cut the voice clip, or keep the original.
- **Know when to stop, and say so.** Some lines stay guesses. Put them in your
  report as things to listen for rather than presenting them as certain.

When your session can play audio to the model, listen to uncertain exchanges
with the picture, then compare them with the rendered mix. Say which scenes
you actually heard. With text and frames alone, leave listening judgments open.
Give the user specific things to check and A/B choices with file paths and
timestamps (attach the files if your harness can). Their verdicts on taste
and on what may be cloned or shared are final.

## Before you start

- Handle setup for the user. If the repository isn't local yet, clone it, then
  follow [docs/setup.md](docs/setup.md) to install and verify missing tools,
  VoiceStudio and models. Reuse working installations and fix routine setup
  issues yourself. Ask the user only for choices or steps that need them, such
  as signing in, accepting a model license or granting required permissions.
  `python scripts/setup.py` (`python3` on macOS/Linux) initializes the pinned
  `vendor/VoiceStudio` submodule and installs its Python environment. Use
  `--init-only` to update sources while keeping an existing GPU environment.
- With no suitable GPU on this machine, the job can run on a rented Linux
  NVIDIA box that you direct over SSH: read [docs/cloud.md](docs/cloud.md)
  first. The user agrees to each rental. Their account may hold other agents'
  boxes: label yours `dub-anything/<slug>` when you rent it, never stop or
  destroy a box with another label or none, and destroy yours once the dub is
  verified in the user's library. Rent it with its watchdog, which stops a box
  left alone.
- A job's working files are in its own folder, `work/jobs/<slug>/`. What is
  worth keeping sits at its top: `job.json`, report and `NOTES.md`, its cast
  (`voices.json`, `voices/`), each part's work (`parts/NN/`) and `scratch/`.
  Everything the job can make again is in its `bulk/`: the working copy of the
  source, split parts and renders, per-line references, kept takes, sign sheets
  and logs. VoiceStudio's folder for a part is `dub_jobs/<slug>-NN`, outside the
  job, and disposable too. A part is still named `<slug>-NN` on the command
  line. Put anything you make for a job yourself (probe scripts, frames,
  listening experiments) in its `scratch/`, never in `work/`, `bulk/` or the
  job's folder at large. See the [file table](docs/directing.md#files). The
  final verified dub replaces the original library video (step 6).
- `work/NOTES.md` (git-ignored, may not exist) has this machine's paths,
  hardware and installs; each job's `NOTES.md` has the show's: story, cast,
  word choices. Read both, and add to the job's when you learn something about
  a show.
- The scripts are in `scripts/`. Run them from the repo root with VoiceStudio's
  Python (on Windows: `vendor\VoiceStudio\.venv\Scripts\python.exe scripts/fit.py <part>`;
  on Linux: `vendor/VoiceStudio/.venv/bin/python scripts/fit.py <part>`;
  on macOS: `vendor/VoiceStudio/.venv/bin/python scripts/fit.py <part>`).
  With `VOICESTUDIO_DIR` set, use that checkout's virtualenv instead.
  A script named alone in these docs (`fit.py`) is one of them.
  Make sure `OMNIVOICE_DATA_DIR` / `OMNIVOICE_CACHE_DIR` are set in the shell if using
  custom paths (on macOS, standard defaults in `~/Library/Application Support/OmniVoice`
  and `~/Library/Caches/OmniVoice` are used automatically when unset; on Linux,
  VoiceStudio's `~/.omnivoice` and Hugging Face's `~/.cache/huggingface/hub`).
- The VoiceStudio backend must be up: `scripts/backend.py status`.
  `scripts/backend.py start` starts it detached from your shell, so it outlives
  your session, and waits until it answers (`restart` after a driver/system
  update, or when renders crawl). `scripts/dub_anything.py run` starts it too.
  Every job on the machine shares it: `stop`, `restart` and `unload` wait for
  the GPU lock, so a render in progress (yours or another job's) finishes its
  step first. `--now` skips the wait, for a backend wedged under a tool that
  still holds the lock.
- Tools in their own environments (`scripts/dub_anything.py run` starts them itself):
  - `separate.py`:
    macOS: `uv run --no-project --python 3.11 --with torch --with audio-separator --with onnxruntime python scripts/separate.py <clip> ...`
    Windows and Linux: `uv run --no-project --python 3.11 --index https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match --with torch==2.8.0 --with audio-separator --with onnxruntime python scripts/separate.py <clip> ...`
    Windows with an AMD GPU: the same with VoiceStudio's ROCm torch in place of the
    CUDA index and torch (`scripts/gpu.py` prints the arguments; `dub_anything.py` uses them itself)
  - `second.py`: `uv run --no-project --python 3.12 --with sherpa-onnx --with soundfile --with scipy --with pykakasi --with huggingface_hub python scripts/second.py <clip> ...`
  - `subs.py` (burned-in captions):
    macOS: `uv run --no-project --python 3.12 --with rapidocr --with onnxruntime python scripts/subs.py <clip>`
    Windows and Linux: `uv run --no-project --python 3.12 --with rapidocr --with "onnxruntime-gpu[cuda,cudnn]==1.23.2" python scripts/subs.py <clip>`
    (with an AMD GPU, `--with onnxruntime`: the OCR runs on the CPU);
    `signs.py` (text in the picture to translate) runs the same way
  - `pitch.py`, `contour.py`: `uv run --no-project --python 3.12 --with librosa --with soundfile python scripts/<script>`
  - `vc.py` (the `"american"` voice), which `scripts/dub.py generate` starts
    itself: it needs uv on PATH and a Chatterbox clone in `vendor/chatterbox`
    (see [docs/setup.md](docs/setup.md)).
- One GPU job at a time is enforced: every GPU tool waits for the GPU lock
  (`gpulock.py`) before it loads a model, and prints who holds it. So you can run
  `asr_words.py` or `fit.py` while `scripts/dub_anything.py run` renders; they queue.
  Several jobs can run at once the same way: their steps take turns on the GPU,
  so two dubs finish no sooner than one after the other. A job has one `run` at
  a time: a second one on the same job is refused and names the first.

## A dub, start to finish

The user asks for a video to be dubbed. `scripts/dub_anything.py` does the machine
work; you direct.

1. **Intake.** Confirm the source file and the language pair: Japanese →
   English, Spanish → English (`--source es`), Korean → English (`--source
   ko`), Chinese → English (`--source zh`, checked on Mandarin), English → Japanese
   (`--source en --target ja`), English → Spanish (`--source en --target es`)
   or English → Cantonese (`--source en --target yue`), the pairs the scripts know (`PAIRS` in
   `scripts/dubbing/languages/`). Add a pair that isn't there first, as
   [docs/languages/README.md](docs/languages/README.md) says under "Adding a
   language": the module, a short test dub measured with and without per-line
   references, the pair's entry. Tell the user it's new and what you checked,
   and suggest they send it back to the project as a pull request. Use the actor's
   voice with their native accent by default (`--voices actor`), without asking
   the user to choose. For English dubs, honor requests for American English
   (`--voices american`) or both (`--voices both`); with both, the actor's voice
   plays by default. Other target languages use the actor's voice.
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
   `scripts/dub_anything.py new <video> [--director-model MODEL] [--source es|ko|zh|en --target en|ja|es] --voices actor|american|both|none [--whole A-B ...] [--captions|--subtitles|--auto-text] [--signs]`
   (`--voices none` subtitles the video instead: see "Subtitles only" below)
   (`--captions` when the picture carries burned-in closed captions,
   `--subtitles` when a film subtitles its foreign-language speech in the
   picture, `--auto-text` to inspect both styles and signs when unsure,
   `--signs` when it has text worth translating: title cards,
   explainer diagrams, pages to read). For a later episode of a show already
   dubbed, add `--voices-from <its slug>` to cast from that job's voices. Record
   the show and the choice in the job's `NOTES.md`.
2. **Start the machine** in the background and leave it running:
   `scripts/dub_anything.py run <slug> --watch`. It splits; preps, separates and
   drafts the first part (a few minutes: start casting and directing it), then
   the rest four parts at a time, so drafts keep coming; runs `second.py` on the
   CPU; renders each part in each voice as soon as you mark its script ready,
   with QA rounds, ahead of any prep still to do; and delivers when every part
   is done. Follow it with `scripts/dub_anything.py status <slug>` and the logs in
   `work/jobs/<slug>/bulk/logs/`. To audit the finished parts before anything is
   packaged, `scripts/dub_anything.py hold <slug> --reason "..."` holds delivery
   until `hold <slug> --release`.
3. **Direct, part by part** ([docs/directing.md](docs/directing.md)). Cast the
   voices (`cast.py`, `frames.py`, the job's `voices.json`) from the first parts
   ([Prep, draft and cast](docs/directing/prep-and-cast.md)).
   Write each part's `script.json` from its `draft.json` and the `second.py` log,
   ending each window in a pause with nobody else inside it. Then
   `scripts/check.py <part>`: in one pass it checks the script's structure,
   moves window edges (`edges.py --apply`; check long `skip`s by hand, and
   re-read the lines it moved before editing them), finds echo and PA
   (`tails.py`) and predicts every line's fit in each of the job's voices
   (`fit.py`), printing only what needs a look. Fix everything marked `!`
   (every `OVER?`, among others) and snap the windows of lines that fall back
   to the character's reference. Review every `SHORT?` for
   omitted meaning, source pauses and quiet-reference estimation errors before
   expanding the translation; never invent padding to satisfy a prediction. Check
   the actual take's fit after rendering. With the American voice in the job,
   a line that needs other English
   for that voice alone gets `"text_us"`. With `--signs`, translate the text in
   the picture the viewer needs into the part's `"signs"` from `signs.py`'s
   sheets, and check them with `scripts/signs.py <part> --preview`. Give each
   guess a `"listen"` note (who says it, a misheard word): it goes into the
   report. A part that stays original gets `"lines": []`. Then
   `scripts/check.py <part> --ready` checks it once more and marks it ready
   when nothing must be fixed (or `scripts/dub_anything.py ready <slug> <NN>`):
   it renders by itself.

   For Japanese → English in the actor's voice, use `"line_ref": true` and
   `"ref_prefix": false` in `render`: clean current-line Japanese supplies the
   voice and performance. Keep `dips`, `cast_lines`, `fill` and `predict_speed`
   on. For unsafe references, choose a complete, ordinary three-to-five-second
   utterance from the same speaker and route it with `fallback_voices`; keep
   that fallback consistent through the scene. For an unreviewed recurring
   voice, audition the fallback on a few generated target-language lines;
   check clarity, pace and scene fit as well as source cleanliness and identity.
   Save uncertain choices for a small post-dub A/B page. Inspect laughter and other
   nonverbal tails even when transcript checks pass. Use a shared prefix only
   for an explicit listening comparison. See the reference-selection notes in
   [Render](docs/directing/render.md).
4. **When `run --watch` stops.** Exit 0: delivered. Exit 2: a part is blocked
   (`status` says why: lines that don't fit their window, or a render that
   failed twice). Fix the script and start `run --watch` again; the part
   renders again by itself. A block is logged as `BLOCKED` the moment it
   happens, and the run goes on with every other part that can render or
   prepare: it stops only when that part is still blocked and nothing else is
   left to do. So watch the log for `BLOCKED` and fix the script at once: a
   block fixed while the machine is busy never stops the run. A render or QA failure with an unchanged script is
   retried when `run` starts again, so fix its cause first
   (`scripts/backend.py restart` for "out of memory" or "Generation failed").
   Tell the user at once about anything you can't fix.
5. **Triage.** The report (`work/jobs/<slug>/report.md`) lists what QA still
   flags after a fresh take (or three rounds). Reword what a voice can't say (that part renders
   and delivers again by itself). Leave names and near-misses for the user's
   ears.
6. **Hand over.** Delivery records the Dub Anything name, build and Git
   commit, UTC dub date, languages, voice modes, directing model and speech
   engines in the video's metadata and checks the tags with ffprobe.
   It replaces the original library file with the verified dub
   after checking the library input and staged delivery against their SHA-256
   hashes. Always deliver Matroska under the original basename. For example,
   `Film.mp4` becomes `Film.mkv`, and an existing `Film.mkv` is replaced in place. See
   [Package](docs/directing/package.md#6-package) for retries and older jobs.
   Its path and hash are in `job.json` (`delivered.published`) and the report.
   Note them in the job's `NOTES.md` and give the user that path. The file has
   the dub tracks first (the default voice plays), the original audio after
   them, the dub's subtitles on, and the original's transcript (with signs:
   the dub's subtitles styled with the signs placed, and a signs-only track). Every
   copied stream was checked against its source before the working source
   copy was replaced. Give the user the listen list with film times, and send
   a notification if they may be away.
7. **Close out storage for every job.** After verified delivery,
   `scripts/dub_anything.py cleanup <slug>` lists what the job keeps and what
   it can delete (its `bulk/` and its VoiceStudio folders, exports included),
   with sizes, and checks the published dub's hash. Report the deletable size
   and record cleanup as pending while the user listens. Once the user accepts
   the dub or requests cleanup, carry it out without asking again:
   `cleanup <slug> --delete` deletes exactly that list, and refuses while the
   dub isn't verified in the library. Record the freed space in the job's
   `NOTES.md`. See [storage cleanup](docs/directing/package.md#7-storage-cleanup)
   for what must survive, idle dependency caches and unfinished jobs.

**Subtitles only.** When the user wants a video subtitled rather than dubbed,
make the job with `--voices none` (any two languages with a module in
`scripts/dubbing/languages/`; the VoiceStudio backend isn't used). The machine splits,
takes out each part's audio, separates, drafts and reads the signs as for a dub;
you write each part's `script.json` for reading instead of for the lips (no
`voice`, everything heard gets a line), check it with `fit.py` (reading speed:
fix every `FAST`, `LONG` and `SPLIT?`) and mark it ready. Nothing renders: when
every part is ready, `run` delivers `<name> (subtitled).mkv` (the source's video
and audio, the translation on by default with the signs placed, the
transcript) and the translation's `.srt` beside it. See
[Subtitles only](docs/directing/subtitles.md).

**A long video: direct in parallel.** The machine work is a few hours for a
feature film, and directing it alone takes longer. Direct the first two or
three parts yourself: cast every voice you can and write the show's notes in
the job's `NOTES.md` (characters, who calls whom what, word choices, running jokes,
names a clone can't say). Then hand batches of parts to subagents with those
notes, docs/directing.md, docs/directing/translate.md, docs/directing/gotchas.md
and the two languages' notes (not the other phase pages: casting, rendering,
QA and delivery stay with you, and each page a subagent reads is re-read on
every turn it takes), each writing its parts' `script.json` and running
`scripts/check.py` on it without marking them ready. Give them the keys to use for
characters you expect in several batches; they add any other voice with
`scripts/voices.py add` only (it
locks `voices.json` and refuses a key that exists). Two directors whose batches
share a scene can still build the same new character under two keys, minutes
apart: compare new voices with `scripts/voices.py sim` and keep one. Read their
scripts for consistency (names, terms, a character's voice) before you mark each
part ready, and keep the notes current as they report new characters or words. Hold the ready marks
until the last parts are drafted: a ready part renders before any more prep, so
early ready marks starve the directors still waiting for drafts, while the GPU
stays just as busy either way. Spawn the later parts' directors early; they
wait for their drafts. Their `asr_words.py`, `fit.py` and `voices.py` calls
queue for the same GPU lock as the machine (in one film, parts rendered at a
third of their pace, 28 against 10 minutes a part, while seven directors
worked), so have them re-listen to the stretches in doubt, not whole parts.
With `--signs`, the text in the picture can go to subagents of its own while
the directors write: each keeps a part's signs in a file and merges it with
`scripts/signs.py <part> --set <file>`, which leaves the lines alone. A
director's upload replaces the whole script and the signs with it, so hold the
delivery (`hold <slug>`), and merge every signs file once more after the last
script change, before you release it.

Budget a feature film in both voices at about seven hours, nearly all of it GPU
work: about half the American voice (some 2.5 times the actor's voice per
line), a quarter preparing the parts. Parallel directing finishes hours before
the renders. Rewording a line of a part that's already final is fine while
`run` goes on: that part renders again before delivery. A `listen` or `note`
remark renders nothing, so add them whenever you learn something.

**Alerting the user.** At once, by notification if your harness has one: the
backend won't start, the source can't be split or prepped, the disk is
filling, or a part is blocked and you can't fix it. At the end: the delivered
file and the listen list.

**By hand.** The steps `scripts/dub_anything.py run` takes can be run one by one
(docs/directing.md, "Workflow", and its phase pages): `split.py`, `dub.py prep` (it runs
`separate.py`; subtitles-only parts need it run after), `subs.py`, `draft.py`, `second.py`, then per part `dub.py generate
--match-level` and `lineqa.py --reroll`, and `assemble.py` and `deliver.py` at
the end, each from `scripts/`. Only when many of a character's fallback lines
sound wrong: `scripts/register.py report`, `build`, `route --apply`, `check`.

## Ground rules

- `videos/` and `work/` are never committed: they hold copyrighted source,
  transcripts and references to real people's voices.
- Commit directly to `main`; no feature branches.
- Format Python with `uvx ruff format` and lint it with `uvx ruff check`
  before committing (settings in `ruff.toml`). `.githooks/pre-commit` checks
  both once a clone turns it on ([docs/setup.md](docs/setup.md)). A long ffmpeg
  command keeps its hand layout, flag beside value, with `# fmt: skip`. List any
  formatting-only commit in `.git-blame-ignore-revs`.
- Run the tests before committing a change to the scripts, from the repo root
  with VoiceStudio's Python: `python -m unittest discover -s tests`. They need
  no GPU or backend. CI (`.github/workflows/ci.yml`) runs ruff and the tests on
  every push.
- Preserve original sources through verification. Package on the job-local
  working source, then let the runner replace the library input with the
  verified dub at handover. Preserve delivered videos, voice references and
  requested review artifacts. Delete a job's `bulk/` and VoiceStudio folders only
  within an explicit cleanup authorization, with `dub_anything.py cleanup
  <slug> --delete` after its listing checks out. A request to reclaim space authorizes
  deleting the identified generated intermediates and regenerable caches in
  that scope; avoid repeated confirmation. Preserve unfinished jobs unless the
  user explicitly abandons them.
- Keep the independent checks even when you can hear the audio. Use careful
  ASR, VAD, speaker embeddings, frames, `fit.py`, `qa.py`, and per-line
  transcription of the rendered clips. Then tell the user what to listen for.
- When you learn something general about dubbing, put it in the phase's page
  in `docs/directing/` (or `docs/directing.md` when every phase needs it), or in
  `docs/languages/<code>.md` when it's about one language. Show-specific notes go in the job's `NOTES.md`.
- Keep production titles, real cast names, dialogue excerpts, scene descriptions
  and source-specific measurements in ignored `work/` files. Documentation,
  diagrams, examples and commit messages must use generic descriptions and
  invented speaker labels and dialogue.
