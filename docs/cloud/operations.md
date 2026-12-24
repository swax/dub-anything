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
- **Scan the signs on the CPU, beside the renders.** With `--signs` the runner
  reads a part's text on the GPU only when no ready part is waiting to render,
  so on a long film the scans pile up after the last render, and the signs
  can't be translated until then. A GPU scan also holds the GPU lock while
  ffmpeg decodes the part on the CPU: on an 8.8-core box the GPU sat idle for
  four minutes a part while the renders waited. Run `media.py signs` in an
  environment with plain `onnxruntime` instead (`--with onnxruntime`; the OCR
  then never takes the lock), niced, from a small script in the job's
  `scratch/` that claims each part with `mkdir` before it scans it, so two
  copies working from either end of the film never scan one part twice. Each
  took 11-17 minutes a part at `--fps 1` beside the renders, and the signs were
  translated while the parts rendered.
- **Hear the finished mixes as they come.** Start `scripts/qa.py watch <slug>
  --wait` detached beside the runner once the first parts render. It hears each
  final part's mix in turn on the GPU, so the check of the whole film is done
  soon after the last render ([QA](../directing/qa.md#review-speech)).

### Direct, test and back up the job

- **Direct over SSH.** Give every director the rental's SSH config and job path.
  Run full-mix transcription, gap sweeps, frame extraction and other media
  analysis on the rental too. Several local CPU recognizers can saturate the
  workstation even while the main pipeline runs on the box. For simultaneous
  CPU Whisper checks on the rental, set `OMP_NUM_THREADS=2` on each command.
  The automatic pool also accounts for CPU affinity and the rented container's
  cgroup v1 or v2 root quota. Run
  `audio.py words`, `cast.py voices`, `media.py frames` and
  `qa.py check` on the box, and copy frames and sign previews down to look at
  them. When uploading a script, copy it to a unique sibling such as
  `script.<director>.pending` in that part's directory, then rename it to
  `script.json` on the box with `mv -f`. Readers see a complete script even
  when another part is being cast during the transfer. `qa.py check`
  rewrites the script when it moves window edges, so copy the box's version
  back before you edit it again. A command with quotes inside quotes (a clip
  list for `cast.py voices add`, Japanese text) goes in a small script: write it on
  your machine, copy it to the job's `scratch/` on the box and run it with
  `bash`. `scp` does not expand `{a,b}` or `*` on the box, so to fetch many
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
  runner keeps the code it started with, and each tool it starts gets the new.
- **Copy each finished script and the cast back as you go** (`voices.json` and
  `voices/` after each casting change). A box lost before delivery takes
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
3. Check the box's label, then `vastai destroy instance <id> -y`, and confirm with
   `vastai show instances`. Without `-y` the CLI asks for confirmation and, with
   no one to answer, aborts. Everything `cleanup` would delete goes with the box.
4. Note the delivered path, its hash, the instance ID and what it cost in the
   job's `NOTES.md` (`vastai show invoices-v1 --charges -s <rental date> -e
   <the day after>`: the CLI fails on a start date given alone, and on
   Windows it needs `PYTHONIOENCODING=utf-8` and `--no-color` for its table).
