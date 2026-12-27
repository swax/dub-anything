# Job files and storage

[Workflow](../directing/README.md) · [Script format](script-format.md) · [Voice format](voice-format.md)

## Current layout

A job's working files live in `work/jobs/<slug>/` (`<slug>` is the
name `dub_anything.py new` gave it). What is worth keeping sits at the top of
that folder; everything the job can make again is in its `bulk/`, which is
deleted once the listener accepts the dub:

| Path in the job's folder | What |
|---|---|
| `job.json`, `report.md` | What the job is, where it stands; the report of what to listen for |
| `NOTES.md` | The show's notes: story, characters, running jokes, word choices, decisions pending |
| `say.txt` | How the voices should say names they misread ([format](script-format.md#names-the-voices-misread)) |
| `voices.json`, `voices/<key>.wav`, `profiles.json` | The cast: per character, clean clips of the actor plus their exact transcript; the joined references; their VoiceStudio profiles |
| `parts/NN/script.json` | Part `<slug>-NN`'s directed dub, the real work product. `script.txt` beside it when it was written [as rows](script-format.md#a-script-as-rows) |
| `parts/NN/segments.json`, `ja.srt` | Raw machine transcript, the VoiceStudio job id and the language pair (`prep` overwrites them; the `.srt` is named for the source language) |
| `parts/NN/` | The rest of the part's work: `draft.json`, `second.json`, `state.json`, `signs.json`, `heard.json`, `pitch.json`... `parts/NN.us/` is its American voice |
| `scratch/` | Your own scripts, probes, frames and listening experiments: never anywhere else in the repo |
| `bulk/media/` | The working copy of the source (`source/`, which delivery replaces) and `<slug>.<ext>`, the link the split reads |
| `bulk/split/` | The parts and `parts.json` (`parts.partial.json` while the split runs: the parts it has finished); `bulk/split/dubbed/` the renders and the assembled dub |
| `bulk/parts/NN/` | A part's per-line references (`refs/`), kept takes (`takes/`), emotion references and sign sheets (`signs/`) |
| `bulk/logs/` | The runner's logs, one per step |

A part is still named `<slug>-NN` on every command line; the scripts find its
folders (`core.part_dir`, and `core.bulk_of` for its bulk). The docs write a
part's folder as `<part>/`; its `refs/`, `takes/` and `signs/` are in its bulk
folder. VoiceStudio keeps each part's stems and takes in its own data folder,
`dub_jobs/<slug>-NN` (`<slug>-NN-us` for the American voice): disposable too.
`work/NOTES.md` holds only what is true of this machine (paths, hardware,
installs). A clip prepped by hand, outside a job, keeps the older layout:
everything in `work/<name>/`, and the shared `work/voices.json`.

## Earlier layouts

A job keeps the layout it was made in. One made before `bulk/` has `media/`
(with `media/split/`) and `logs/` at its top and each part's `refs/`, `takes/`
and `signs/` in `parts/NN/`: every tool still finds them there, and `cleanup`
lists those folders. One made before jobs had folders (parts in
`work/<slug>-NN/`, its cast in the shared `work/voices.json`) is only reported
by `status`: `run` and `cleanup` refuse it. Its voices can still be borrowed.

## Publication and retention

`dub_anything.py new` copies the source into `bulk/media/source/` for packaging.
For dubs, pass `--director-model "<model ID>"` at intake. Delivery tags the
MKV with its date, models and repository commit, then replaces the library
input with [`<title> (dubbed).mkv`](../directing/package.md#library-filenames)
after SHA-256 verification. The final path and hash are recorded in
`job.json` (`delivered.published`). See [Package](../directing/package.md).
`dub_anything.py cleanup <slug>` lists what
the job keeps and what it can delete; `--delete` deletes `bulk/` and the
job's VoiceStudio folders once the published copy checks out.

`work/` and `videos/` are git-ignored: they hold the source, transcripts of it
and references to real voices.

For a rental, [bring the job archive home](../cloud/operations.md#deliver-and-tear-down) to `work/cloud/jobs/<slug>/` before teardown.
