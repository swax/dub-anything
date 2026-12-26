# Direct a feature in parallel

[Workflow](README.md) · [Voice format](../reference/voice-format.md) · [Sign review](translate.md#text-in-the-picture)

## Cast first

The machine work is a few hours for a
feature film, and directing it alone takes longer. Direct the first two or
three parts yourself: cast every voice you can and write the show's notes in
the job's `NOTES.md` (characters, who calls whom what, word choices, running jokes, names a clone can't say).

## Assign batches

Start later directors early so they can wait for drafts. Give them the notes,
[workflow](README.md), [script format](../reference/script-format.md), [translation](translate.md), [gotchas](gotchas.md),
both [language notes](../languages/README.md) and the keys for recurring voices.
Keep casting decisions, rendering, QA and delivery with the lead. Each extra
page is reread on every turn. Each director writes `script.json` and runs
`scripts/qa.py check` without marking a part ready. Add new voices only with
`scripts/cast.py voices add`, which locks `voices.json` and refuses existing keys.

Two directors whose batches
share a scene can still build the same new character under two keys, minutes
apart: compare new voices with `scripts/cast.py voices sim` and keep one. Read their
scripts for consistency (names, terms, a character's voice) before you mark each
part ready, and keep the notes current as they report new characters or words.

## Schedule the GPU

Mark each part ready once you have read it. The runner renders the first one at once,
so you can check the voices early. Then it drafts every part that still needs it before it renders
more: no director waits behind the renders, and the GPU stays just as busy either way.
The directors' `audio.py words`, `qa.py fit` and `cast.py voices` calls
queue for the same GPU lock as the machine (in one film, parts rendered at a
third of their pace, 28 against 10 minutes a part, while seven directors
worked), so have them re-listen to the stretches in doubt, not whole parts.

## Merge signs

With `--signs`, the text in the picture can go to subagents of its own while
the directors write: each keeps a part's signs in a file and merges it with
`scripts/media.py signs <part> --set <file>`, which leaves the lines alone. A
director's upload replaces the whole script and the signs with it, so hold the
delivery (`hold <slug>`), and merge every signs file once more after the last
script change, before you release it.

## Budget and revisions

Budget a feature film in both voices at about seven hours, nearly all of it GPU
work: about half the American voice (some 2.5 times the actor's voice per
line), a quarter preparing the parts. Parallel directing finishes hours before
the renders. Rewording a line of a part that's already final is fine while
`run` goes on: that part renders again before delivery. A `listen` or `note`
remark renders nothing, so add them whenever you learn something.
