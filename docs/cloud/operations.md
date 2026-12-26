# Run and deliver a cloud dub

[Rental rules](README.md) · [Provisioning](provisioning.md) · [Watchdog and recovery](recovery.md)

## Run the job on the box

- **Upload the approved working copy** to `/workspace/videos/` over several connections:

  ```bash
  python scripts/cloud.py transfer send <library film> /workspace/videos/<name>.mp4 -F <config>
  ```

  It checks the SHA-256 against the library original's before the file gets its
  name, and run again after a dropped connection it sends only the missing
  pieces. `--relay <host>` names a second entry in the config for the same box
  (Vast's relay), tried when the direct one fails. Give `new` the uploaded copy, and write
  the original's real path in the job's `NOTES.md`: the box's `job.json` only
  knows the upload.
- **A later episode of a show:** create `work/jobs/<earlier slug>/` on the box first.
  The lender needs a `job.json` for `--voices-from` to find it. A minimal copy with
  its slug, language pair and voice modes avoids transferring library paths.
  Upload only the approved entries of `voices.json`, their matching WAVs in
  `voices/` and any approved show notes. Include the parent voice of each register.
- **Start the machine detached,** so it outlives the SSH command:

  ```bash
  ssh -F <config> box 'cd /workspace/dub-anything && source ~/.bashrc && setsid -f nohup vendor/VoiceStudio/.venv/bin/python scripts/dub_anything.py run <slug> --watch >> /workspace/run.log 2>&1 < /dev/null'
  ```

  Follow `/workspace/run.log` (`tail -F` over SSH, filtered to the step lines,
  `BLOCKED` and errors). `run --watch` exits when every part left is waiting on
  you; start it the same way after you mark a part ready or fix a block.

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
  yourself ([environment](../setup/environments.md#run-a-tool-by-hand)): the
  runner's scan skips what is already read.
- **Hear the finished mixes as they come.** Start `scripts/qa.py watch <slug>
  --wait` detached beside the runner once the first parts render. It hears each
  final part's mix in turn on the GPU, so the check of the whole film is done
  soon after the last render ([QA](../directing/qa.md#review-speech)).

### Direct, test and back up the job

- **Keep the text here and send it.** Write the cast and each part's
  [rows](../reference/script-format.md#a-script-as-rows) in
  `work/cloud/jobs/<slug>/` on your machine (`cast.txt`, `parts/NN/script.txt`), where
  a lost box can't take them. This sends what changed, has the box write and
  check those parts and mark them ready, and prints its report:

  ```bash
  python scripts/cloud.py sync <slug> -F <config>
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

- **Direct over SSH.** Give every director the rental's SSH config and job path.
  Run full-mix transcription, gap sweeps, frame extraction and other media
  analysis on the rental too. Several local CPU recognizers can saturate the
  workstation even while the main pipeline runs on the box. For simultaneous
  CPU Whisper checks on the rental, set `OMP_NUM_THREADS=2` on each command.
  The automatic pool also accounts for CPU affinity and the rented container's
  cgroup v1 or v2 root quota. Run
  `audio.py words`, `cast.py voices`, `media.py frames` and
  `qa.py check` on the box, and copy frames and sign previews down to look at
  them. A `script.json` written by hand goes up under another name, such as
  `script.<director>.pending`, then takes its own with `mv -f`, so readers never see
  half a script. `qa.py check` moves its windows: copy the box's version
  back before you edit it again. `scp` does not expand `{a,b}` or `*` on the box, so to fetch many
  frames or sign sheets, `tar` them there and copy the one file (on Windows,
  unpack it with PowerShell's `tar`: Git Bash's takes `C:` for a host name).
- **Run the tests there.** A PC without VoiceStudio's environment can't run the
  whole suite. To test an uncommitted change to the scripts without touching the
  running job, add a second checkout on the box (`git worktree add --detach
  /workspace/tt HEAD`), apply `git diff --output=<file>` to it (`git apply`;
  a diff piped through PowerShell loses its line endings) and run the tests in
  it with the main checkout's Python. Then commit, push the commit to a branch
  on the box (`git push box:/workspace/dub-anything HEAD:refs/heads/pc`, with
  `GIT_SSH_COMMAND="ssh -F <config>"`) and `git merge --ff-only pc` there: the
  runner keeps the code it started with, and each tool it starts gets the new
  (`cloud.py sync --code` does both).
- **Copy each finished script and the cast back as you go** (`voices.json` and
  `voices/` after each casting change, and any script written there). A box lost before delivery takes
  everything else with it.

## Deliver and tear down

1. Before the box goes, run the checks that need its audio: `qa.py hearings` with
   `--levels` and `audio.py edges --outside` over the film's parts
   ([QA](../directing/qa.md#read-the-hearings-beside-the-script)). Then
   download the video at `delivered.published.path` in the box's `job.json`
   to a temporary file in the local library folder, with
   `scripts/cloud.py transfer get <that path> <temporary file> -F <config>` (a 1.8 GB
   film took under two minutes in six pieces). Verify its SHA-256 against
   the publication receipt and the local source against the recorded intake
   hash (`original_sha256`). Derive [the final filename](../directing/package.md#library-filenames)
   from the **local library input** even when the upload used a short slug.
   Use `delivered_name(Path(local_input))` from `dubbing.media.deliver` to
   omit trailing technical labels and produce `<title> (dubbed).mkv` once.
   Stop on a changed input or conflicting destination. When the name changes,
   publish the new file first, verify its SHA-256 and recheck the local input
   before removing it. Replace an already matching name atomically.
   Preserve the input for older jobs without an intake hash and subtitles-only
   jobs. Keep the latter's ` (subtitled)` name and verify the sidecar too.
2. Copy what the job keeps to `work/cloud/jobs/<slug>/` on your machine:
   `job.json`, `report.md`, `NOTES.md`, `voices.json`, `voices/`, `parts/`,
   `scratch/`, `bulk/logs/` and `bulk/split/parts.json`. The next episode casts
   from these, and the split manifest, which records the actual cut times, lets you
   [compare the mixes](../directing/qa.md#compare-levels-in-the-finished-mix)
   after teardown.

   ```bash
   ssh -F <config> box 'cd /workspace/dub-anything && source ~/.bashrc && vendor/VoiceStudio/.venv/bin/python scripts/cloud.py archive pack <slug>'
   scp -F <config> box:/workspace/dub-anything/work/jobs/<slug>/bulk/<slug>-archive.tar work/cloud/jobs/<slug>/scratch/
   python scripts/cloud.py archive install <slug> work/cloud/jobs/<slug>/scratch/<slug>-archive.tar <the SHA-256 pack printed>
   ```

   Both ends check that the job is delivered and every part is final. Your
   `NOTES.md` and files in `scratch/` stay when the box has others by the same
   name; `install` lists them. In the local archive preserve the rental's
   receipt as `delivered.remote_published` and record the verified local paths in
   `delivered.published.path` and `delivered.published.files`. Update the
   report's movie link. Delete the archive once it is installed.
3. `scripts/cloud.py box <slug> --destroy`: it takes the box by its label, refuses
   while the film named in the archive's receipt isn't on this machine with that hash,
   and confirms the box is gone. By hand: check the label, `vastai destroy instance
   <id> -y`, and look at `vastai show instances` (without `-y` the CLI asks for
   confirmation and, with no one to answer, aborts). Everything `cleanup` would
   delete goes with the box.
4. Note the delivered path, its hash, the instance ID and what it cost in the
   job's `NOTES.md` (`vastai show invoices-v1 --charges -s <rental date> -e
   <the day after>`: the CLI fails on a start date given alone, and on
   Windows it needs `PYTHONIOENCODING=utf-8` and `--no-color` for its table).
