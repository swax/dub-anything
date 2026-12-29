# Run and deliver a cloud dub

[Rental rules](README.md) · [Provisioning](provisioning.md) · [Watchdog and recovery](recovery.md)

## Run the job on the box

- **Upload the approved working copy** to `/workspace/videos/` over several connections:

  ```bash
  python scripts/cloud.py transfer send <library film> /workspace/videos/<name>.mp4 -F <config>
  ```

  `<config>` is `work/cloud/<slug>/config`. The file gets its name once its SHA-256 is
  right; run again after a dropped connection, it sends only the missing pieces.
  `--relay relay` turns to Vast's relay when the direct port fails. Give `new` the
  uploaded copy, and write the original's real path in the job's `NOTES.md`: the box's
  `job.json` only knows the upload.
- **A later episode of a show:** create `work/jobs/<earlier slug>/` on the box first.
  The lender needs a `job.json` for `--voices-from` to find it. A minimal copy with
  its slug, language pair and voice modes avoids transferring library paths.
  Upload only the approved entries of `voices.json`, their matching WAVs in
  `voices/` and any approved show notes. Include the parent voice of each fallback.
- **Start the machine detached,** so it outlives the SSH command:

  ```bash
  python scripts/cloud.py on -F <config> --detach scripts/dub_anything.py run <slug> --watch
  ```

  It names the runner's log: follow that (`tail -F` over SSH, filtered to the step
  lines, `BLOCKED` and errors). `run --watch` exits when every part left is waiting on
  you; start it the same way after you mark a part ready or fix a block.
- **Wait for a program by its process number.** `pgrep -f` and `pkill -f` over SSH
  also find the shell that runs them when their pattern stands in that same command: a
  wait loop then never ends, and `pkill` stops its own command halfway. Bracket a
  letter (`pgrep -f "[q]a.py check"`), or list the numbers with `ps` first.
- **Hold your own CPU scripts to a few threads.** PyTorch starts one for every core
  it sees, 192 on some boxes. A script that measured voices on the CPU that way took
  50 s a part and held up the render beside it for two minutes. Started with
  `OMP_NUM_THREADS=2 nice -n 19`, it took 10 s a part and the render never noticed.

### Split, scan and review

- **Direct while it splits.** Without a hardware encoder a film can take from
  half an hour to 90 minutes to split. The runner prepares and drafts the parts
  already written meanwhile (`bulk/split/parts.partial.json` lists them), so
  cast and direct those. The second recognisers, sign scans and renders start
  after the split. Don't change the cuts once a part is prepared: a split that
  starts again with other cuts stops and names the part folders to delete.
- **The signs are read beside the renders.** With `--signs` the runner scans
  the whole film on the CPU once every part is drafted, whatever the GPU is
  doing: about 35 seconds a minute of film on 13 cores, two frames a second.
  Its log is `bulk/logs/signs.log`. Translate a part's signs as soon as its
  `signs.json` is there. To have one part's now, run `media.py signs <part>`
  yourself: the
  runner's scan skips what is already read. Several scans at once can use up the
  container's CPU quota, which also stalls the renders and checks, and `nice` doesn't
  prevent it. Start each with `taskset -c` on cores of its own, leaving three or
  four free. `--fps 1` halves the work.
- **Hear the finished mixes as they come.** Start `scripts/qa.py watch <slug>
  --wait` detached beside the runner once the first parts render. It hears each
  final part's mix in turn on the GPU, so the check of the whole film is done
  soon after the last render ([QA](../directing/qa.md#review-speech)).

### Direct, test and back up the job

- **Keep the text here and send it.** Write the cast and each part's
  [rows](../reference/script-format.md#a-script-as-rows) in
  `work/cloud/jobs/<slug>/` on your machine (`cast.txt`, `say.txt`, `parts/NN/script.txt`), where
  a lost box can't take them. This sends what changed, has the box write and
  check those parts and mark them ready, and prints its report:

  ```bash
  python scripts/cloud.py sync <slug>
  ```

  Stopping it leaves the check running there. A file that changed on the box since it was
  last sent stops the sync before anything is replaced. After a changed `cast.txt`,
  build the voices on the box first. `--code` also brings the box's checkout to
  your commit. After a review, change rows in many parts at once with
  [`dub.py edit`](../reference/script-format.md#change-rows-in-several-parts)
  `--folder work/cloud/jobs/<slug>`.
- **Run any script there** with its arguments as you'd give them here, Japanese,
  quotes and paths included:

  ```bash
  python scripts/cloud.py on -F <config> scripts/qa.py hearings <slug>-05
  ```

- **Leave the media analysis there too:** transcription, gap sweeps, frames. Several
  local CPU recognizers can saturate the workstation. For simultaneous CPU Whisper
  checks on the rental, set `OMP_NUM_THREADS=2` on each command. To fetch many frames
  or sign sheets, `tar` them on the box and copy the one file: `scp` does not expand
  `{a,b}` or `*` there (on Windows, unpack it with PowerShell's `tar`: Git Bash's takes
  `C:` for a host name).
- **A `script.json` edited there by hand** goes up under another name, then takes its own
  with `mv -f`, so readers never see half a script. `qa.py check` moves its windows: copy
  the box's version back before you edit it again. Copy such scripts back as you go: a
  box lost before delivery takes them with it.
- **Run the tests there** when this PC lacks VoiceStudio's environment. For an uncommitted
  change, add a second checkout on the box (`git worktree add --detach /workspace/tt
  HEAD`), apply `git diff --output=<file>` to it (a diff piped through PowerShell loses its
  line endings) and use the main checkout's Python. Then commit and `cloud.py sync --code`:
  the runner keeps the code it started with, and each tool it starts gets the new.

## Deliver and tear down

1. Before the box goes, run the checks that need its audio or its scans: `qa.py
   hearings` with `--levels` and `audio.py edges --outside` over the film's parts
   ([QA](../directing/qa.md#read-the-hearings-beside-the-script)), and `media.py
   signs <slug> --left` for large text without a sign
   ([Translate](../directing/translate.md)). Read what [the check of the finished
   film](../directing/qa.md#check-the-finished-film) put in `report.md`: a join or a part out of
   step is easy to mend while the parts are there.
2. `scripts/cloud.py home <slug> "<library input>"`, with the file on your machine that
   the job was made from. It brings the film in under [its final
   name](../directing/package.md#library-filenames) (1.8 GB took under two minutes) and
   the job into `work/cloud/jobs/<slug>/`, each checked against the box's receipt. It
   stops before the first download on a changed input or a name another file has. The
   next episode casts from that folder, and its split manifest lets you [compare the
   mixes](../directing/qa.md#compare-levels-in-the-finished-mix) after teardown.

   Run it again after a failure, or after a second delivery: the new film replaces the
   one this job brought before. Your `NOTES.md` and files in `scratch/` stay when the box
   has others by the same name; it lists them.

   The input is still in the library afterwards, unless it already had the final name.
   Move it to the recycle bin rather than deleting it: the dub holds its streams, but
   nobody has watched it yet.
3. `scripts/cloud.py box <slug> --destroy`: it takes the box by its label, refuses while
   the film isn't on this machine with the receipt's hash, confirms the box is gone, and
   prints what it was charged. By hand: check the label, `vastai destroy instance <id> -y`
   (without `-y` it asks, and aborts with no one to answer), and look at `vastai show
   instances`. Everything `cleanup` would delete goes with the box.
4. Note the delivered path, its hash, the instance ID and what it cost in the
   job's `NOTES.md`. Vast bills the last minutes a little later, so the printed charge
   can still grow by a cent or two. To look again, search the output of
   `vastai show invoices-v1 --charges -s <rental date> -e <the day after>
   --latest-first --limit 100 --raw` for `instance-<id>`: its table cuts the columns
   short and shows the oldest 20, and a start date alone fails.
