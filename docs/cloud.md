# A rented GPU box

When the machine at hand has no suitable GPU, run the job on a rented Linux
NVIDIA box and direct it over SSH. Everything runs on the box: the scripts read
the backend's job folders directly, so the repo, VoiceStudio, the models and the
job all live there. Your machine keeps the library original, gets the delivered
file back, and keeps the job's notes, cast and scripts.

Checked on [Vast.ai](https://vast.ai) with a single RTX 3090 (December 2026).
A half-hour episode in the actor's voice, with signs, took 48 minutes of machine
work there and 2.3 billed hours with setup and directing: about $0.67 at
$0.26/hour. Directing is the bottleneck, and at that rate an idle hour costs
little, but a box nobody watches bills all night: rent it with the
[watchdog](#if-you-go-away-the-watchdog). Another provider's Ubuntu box works
the same way from "Set up the box" on (without the watchdog, which uses Vast's
API).

While the box exists, the source video and the voice references sit on a
third party's hardware. Tell the user so before the first rental.

## What the user does

- A Vast.ai account with credit, and their SSH public key on it.
- The API key: they run `vastai set api-key <key>` themselves. Never handle it.
- Agree to each rental, and to the model terms that box needs, in **one
  question per dub**: the offer, its hourly price and bandwidth prices, the
  rough total, and the terms of each model the backend marks `required` (for the
  actor's voice, OmniVoice's: non-commercial weights; IndexTTS's too with the
  American voice), with a link. On their yes, rent, and pass the terms to setup
  (`--accept-terms`). Then run the dub to the end without stopping to ask; the
  next question is the listen list. The terms are identified by the
  fingerprint the backend reports (`/models/licenses/acceptance/<repo>`); keep
  the one the user last accepted in `work/NOTES.md`. When they explicitly
  authorize reuse on future rentals, save the exact `repo=v2:<64 hex digits>`
  in `work/cloud/model-terms.txt`, one acceptance per line. Copy that file
  beside the uploaded setup script on each new box. Setup reads it automatically
  and compares each fingerprint with the backend's. An absent file leaves
  one-rental acceptance available through `--accept-terms`. If the terms
  change, show the new terms to the user first. A user can also set a standing
  limit ("any box up to this hourly price, without asking"): note it in
  `work/NOTES.md`, rent within it, and tell them which box you picked, its
  price and the expected total. The same goes for replacing a box that proved
  bad.
- A Hugging Face login on their own machine (`hf auth login`), from the account
  that accepted the pyannote licences. Its token file is copied to each box
  (below); they agree to that once.

## Label every box

The account may be shared with agents working on other projects, and
`vastai show instances` lists every box on it. The label says whose each is:

- **Label at rental:** `--label dub-anything/<slug>`, with the job's slug. For a
  box rented without one: `vastai label instance <id> dub-anything/<slug>`.
- **Act only on your own label.** `vastai show instances --label
  dub-anything/<slug>` finds yours. Never stop, reboot, relabel or destroy a box
  with another label or none (`--label ''` lists those). If one looks
  abandoned, tell the user rather than touching it.
- **Destroy by ID, after checking its label,** and destroy rather than stop when
  the job is done: a stopped box keeps billing for its disk and can lose its GPU
  to another renter.
- **Record the instance ID and label in the job's `NOTES.md`.** Vast's invoices
  (`vastai show invoices-v1 --charges`) name only the instance ID, so that
  record is how a charge is traced back to its job.

## Choose and rent

`uv tool install vastai` installs the CLI. Searching works without the API key.

- **Spec:** one 24 GB card (RTX 3090 or 4090), a verified host, a driver with
  CUDA 12.8 or later, 8 or more vCPUs, 32 GB of RAM, and a 150 GB disk: room
  for the environments, the models and a film's working files.
- **Prices beyond the hourly rate:** disk and bandwidth vary many times over
  between hosts. A fresh box downloaded 26 GB for the actor's voice alone, and
  the American voice adds about 15 GB. Prefer hosts cheap on both.
- **Skip hosts where Hugging Face is blocked** (mainland China, Hong Kong): the
  models won't download.
- **Check where a host really is.** The listed location is the host's word. One
  listed in the United States had its address in mainland China and reached the
  internet through a proxy: uploads at 1.2 MB/s, four seconds for every SSH
  command, Hugging Face at a fifth of the advertised speed. Another, listed in
  Europe, had its address in China as well. `scripts/cloud_offers.py` runs the
  search below and looks up each offer's public address, marking with `!` the
  ones that are in another country than their listing or can't reach Hugging
  Face.

```bash
python scripts/cloud_offers.py [--max-price 0.40]   # the search below, with each host's real location
vastai search offers 'gpu_name=RTX_3090 num_gpus=1 verified=true rentable=true cuda_vers>=12.8 reliability>=0.98 cpu_cores_effective>=8 cpu_ram>=31 disk_space>=150 inet_down>=300 inet_up>=200 geolocation notin [CN,HK]' -o 'dph_total' --storage 150
vastai create instance <offer id> --image nvidia/cuda:12.8.1-runtime-ubuntu22.04 --disk 150 --ssh --direct \
  --label dub-anything/<slug> --env '-e DUB_LABEL=dub-anything/<slug>' --onstart scripts/cloud_onstart.sh
vastai show instance <id>      # until its status is "running"
vastai ssh-url <id>
```

- **Search twice, then rent.** Search once at the start, do the job's local
  intake (hash the source, skim it for whole blocks and text in the picture),
  and search again just before renting. The cheapest offers come and go within
  minutes: in one ten-minute intake, three of the fourteen cheapest offers left
  and the new cheapest appeared. Don't wait a fixed time for a better price: at
  these rates fifteen minutes of waiting saves cents, while the directing is
  what sets the job's length.
- **Keep the instance's key out of sight.** `create instance` answers with the
  new instance's ID (`new_contract`) and its own API key (`instance_api_key`,
  the one the watchdog uses). Print only the ID and `success`: filter the reply
  rather than showing it, and never write the key into notes or logs.
  `success: false` with an ID means the GPU was already taken: see the next
  point.
- **On Windows, set `PYTHONUTF8=1`** for the CLI: `vastai show instances` and
  `show user` otherwise stop on a character the console's code page lacks
  (`'charmap' codec can't encode`).
- **An instance that stays `loading` was never started.** When another renter
  takes the GPU between the search and the rental, the instance is created
  stopped (`intended_status: stopped` in `show instance --raw`), and `vastai
  start instance` answers "Required resources are currently unavailable". It
  bills for its disk while it waits. Destroy it (after checking its label) and
  rent the next offer. The cheapest offers are the most contested: once, the
  two cheapest went this way within a minute of the search, and an offer that
  had stayed listed through both searches started at once.
- **Try the box before you load it.** As soon as it runs, check the GPU, time a
  download from Hugging Face and an upload of a few tens of megabytes, and see
  how long one SSH command takes:

  ```bash
  ssh -F <config> box 'nvidia-smi --query-gpu=name,memory.total --format=csv,noheader; curl -sL -o /dev/null -m 40 --range 0-314572799 -w "%{speed_download} B/s\n" https://huggingface.co/Systran/faster-whisper-large-v3/resolve/main/model.bin'
  ```

  A good box downloads at tens of megabytes a second and answers in about a
  second. One that doesn't costs more in waiting than the minutes already
  billed: destroy it and rent another before the token or the source goes up.
- **Count the cores you really get.** `nproc` shows the host's cores, not your
  share: that is the container's CPU quota (`cat /sys/fs/cgroup/cpu.max`, quota
  and period in microseconds, so `880000 100000` is 8.8 cores). With cgroup v1,
  read `cpu.cfs_quota_us` and `cpu.cfs_period_us` under `/sys/fs/cgroup/cpu/`
  or `/sys/fs/cgroup/cpu,cpuacct/`. This quota is about the
  offer's `cpu_cores_effective`. One box showed 64 cores and ran on 8.8. The
  image's ffmpeg can't reach the card's video encoder either: the container gets
  only the driver's compute and utility parts (`NVIDIA_DRIVER_CAPABILITIES`), so
  `split.py` falls back to libx264 on those few cores. A two-hour film took 90
  minutes to split there, the longest single step of the job. Don't count on
  `-e NVIDIA_DRIVER_CAPABILITIES=all` in `create instance`'s `--env` to expose
  NVENC: tried on one RTX 3090 host, the encoder still wasn't available. Check
  a box with the probe `split.py` runs, an `h264_nvenc` encode of a blank
  frame. Without it, prefer offers with more
  effective cores, and start on the parts while the split runs (see
  [Run the job on the box](#run-the-job-on-the-box)).

That image is a plain Ubuntu 22.04 with CUDA 12.8. `--onstart` gives the box a
startup script that starts the [watchdog](#if-you-go-away-the-watchdog) at the
first boot and after every restart (fetched from GitHub until setup has cloned
the repo; Vast caps a startup script at about 4 KB, too small for the watchdog
itself), and `DUB_LABEL` tells it whose box it is. Billing starts when the box
comes up. A host's direct SSH port can time out; Vast's relay (`ssh_host` and
`ssh_port` in `vastai show instance <id> --raw`) works then, and sometimes
needs a second connection attempt. Keep the box's SSH settings (host, port,
`User root`, a `known_hosts` of its own, `ConnectionAttempts 4`) in a config
file under `work/cloud/`, so every command is `ssh -F <that file> box '...'`.

## Set up the box

If the directing machine already has a complete VoiceStudio pyannote install,
copy its three model-cache directories into `/workspace/VoiceStudioData/models/`:
`models--pyannote--speaker-diarization-3.1`, `models--pyannote--segmentation-3.0`
and `models--pyannote--wespeaker-voxceleb-resnet34-LM`. Preserve snapshots,
weights and revision markers. Setup checks the backend's installed-engine
inventory and selects this local bundle without a Hugging Face login.

For saved model acceptance, copy `work/cloud/model-terms.txt` beside
`/workspace/cloud_setup.sh` before running setup. Run the script with no
acceptance arguments to apply the saved fingerprints. Keep that file private
to the directing machine and its job instances.

Downloading the gated pyannote model on the box requires the user's Hugging
Face login. With their permission, copy the token file without opening or printing it (on
Windows it is `%USERPROFILE%\.cache\huggingface\token`):

```bash
ssh -F <config> box 'mkdir -p -m 700 ~/.cache/huggingface'
scp -F <config> ~/.cache/huggingface/token box:.cache/huggingface/token
scp -F <config> scripts/cloud_setup.sh box:/workspace/
ssh -F <config> box 'bash /workspace/cloud_setup.sh --accept-terms k2-fsa/OmniVoice=<fingerprint>'   # --american for both voices
```

It follows [setup.md](setup.md)'s Linux path: system packages, uv, the repo and
the pinned VoiceStudio under `/workspace/dub-anything`, the backend, and the
models, then pyannote with that token. Each step skips what is already done, so
run it again after a failure. A working backend took about five minutes, and
setup about fifteen in all. Run it detached (`setsid -f nohup bash
/workspace/cloud_setup.sh ... > /workspace/setup.log 2>&1 < /dev/null`) and
follow the log, so a dropped connection doesn't stop it halfway.

When an actor job alternates between preparation and short auditions, add
`--eager-tts` to setup to skip compilation on repeated model loads. This
changes the VoiceStudio performance preference on that rental. It applies
from the next model load and survives restarts. Without the flag setup
leaves the existing preference alone. For long uninterrupted renders,
compare warm throughput first. See [cold starts](directing/machine.md).

The script clones the repo from GitHub. To run commits your machine has and
GitHub doesn't (a fix made for this job), give the box the repo first, then
start the script, which only pulls fast-forward and so keeps them:

```bash
ssh -F <config> box 'apt-get update -qq && apt-get install -y -qq git && git clone -q https://github.com/swax/dub-anything.git /workspace/dub-anything'
GIT_SSH_COMMAND="ssh -F <config>" git push box:/workspace/dub-anything HEAD:refs/heads/pc
ssh -F <config> box 'cd /workspace/dub-anything && git merge --ff-only pc'
```

Later fixes go up the same way while the job runs (a script is read afresh by
each tool that starts).

With no token file there, the user can type one in instead (a read token,
answering `n` to the git-credential question), then the script runs again:

```bash
ssh -t -F <config> box /workspace/dub-anything/vendor/VoiceStudio/.venv/bin/hf auth login
```

The token goes with the box when it is destroyed. A read-only token kept for
rented boxes limits what a host could do with it while the box exists. The
model-licence acknowledgements stay the user's, as in setup.md: `--accept-terms`
records only terms the user said yes to for this box, and only while the box
shows those exact terms. It prints any model still waiting for an answer;
nothing renders until it has one.

- The script exports `OMNIVOICE_DATA_DIR`, `OMNIVOICE_CACHE_DIR` and
  `HF_TOKEN_PATH` at the top of `~/.bashrc`, above its "not interactive" guard.
  A command sent over SSH still has to `source ~/.bashrc` first.
- Without `HF_TOKEN_PATH` the backend can't see the login's token, and pyannote
  fails with a 401.
- VoiceStudio's optional audio.cpp runtime fails its self-check on that image.
  The script leaves it out; pyannote does the diarisation.

## Run the job on the box

- **Upload the source** to `/workspace/videos/` over several connections:

  ```bash
  python scripts/transfer.py send <library film> /workspace/videos/<name>.mp4 -F <config>
  ```

  It checks the SHA-256 against the library original's before the file gets its
  name, and run again after a dropped connection it sends only the missing
  pieces. `--relay <host>` names a second entry in the config for the same box
  (Vast's relay), tried when the direct one fails. Give `new` the uploaded copy, and write
  the original's real path in the job's `NOTES.md`: the box's `job.json` only
  knows the upload.
- **A later episode of a show:** upload the earlier job's `voices.json`,
  `voices/` and `NOTES.md` into `work/jobs/<its slug>/` on the box first, so
  `--voices-from` finds them.
- **Start the machine detached,** so it outlives the SSH command:

  ```bash
  ssh -F <config> box 'cd /workspace/dub-anything && source ~/.bashrc && setsid -f nohup vendor/VoiceStudio/.venv/bin/python scripts/dub_anything.py run <slug> --watch >> /workspace/run.log 2>&1 < /dev/null'
  ```

  Follow `/workspace/run.log` (`tail -F` over SSH, filtered to the step lines,
  `BLOCKED` and errors). `run --watch` exits when every part left is waiting on
  you; start it the same way after you mark a part ready or fix a block.
- **Don't wait for a slow split.** The runner does nothing else while it splits,
  but `split.py` writes the parts in film order, and the runner skips a part's
  prep, separation and draft when its `segments.json`, `separator.json` and
  `draft.json` are there. So once a few parts are written (every part file but
  the one still growing), run `dub.py prep` on each, then `separate.py` and
  `draft.py` over them together, as the runner would, from a small script in
  the job's `scratch/`. On a box that took 90 minutes to split, twelve parts were
  drafted, and the main voices cast, before the split ended.
- **Scan the signs on the CPU, beside the renders.** With `--signs` the runner
  reads a part's text on the GPU only when no ready part is waiting to render,
  so on a long film the scans pile up after the last render, and the signs
  can't be translated until then. A GPU scan also holds the GPU lock while
  ffmpeg decodes the part on the CPU: on an 8.8-core box the GPU sat idle for
  four minutes a part while the renders waited. Run `signs.py` in an
  environment with plain `onnxruntime` instead (`--with onnxruntime`; the OCR
  then never takes the lock), niced, from a small script in the job's
  `scratch/` that claims each part with `mkdir` before it scans it, so two
  copies working from either end of the film never scan one part twice. Each
  took 11-17 minutes a part at `--fps 1` beside the renders, and the signs were
  translated while the parts rendered.
- **Hear the finished mixes as they come.** Start `scripts/mix_watch.py <slug>
  --wait` detached beside the runner once the first parts render. It hears each
  final part's mix in turn on the GPU, so the check of the whole film is done
  soon after the last render ([QA](directing/qa.md#review-speech)).
- **Direct over SSH.** Give every director the rental's SSH config and job path.
  Run full-mix transcription, gap sweeps, frame extraction and other media
  analysis on the rental too. Several local CPU recognizers can saturate the
  workstation even while the main pipeline runs on the box. For simultaneous
  CPU Whisper checks on the rental, set `OMP_NUM_THREADS=2` on each command.
  The automatic pool also accounts for CPU affinity and the rented container's
  cgroup v1 or v2 root quota. Run
  `asr_words.py`, `voices.py`, `frames.py` and
  `check.py` on the box, and copy frames and sign previews down to look at
  them. When uploading a script, copy it to a unique sibling such as
  `script.<director>.pending` in that part's directory, then rename it to
  `script.json` on the box with `mv -f`. Readers see a complete script even
  when another part is being cast during the transfer. `check.py`
  rewrites the script when it moves window edges, so copy the box's version
  back before you edit it again. A command with quotes inside quotes (a clip
  list for `voices.py add`, Japanese text) goes in a small script: write it on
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

## If you go away: the watchdog

A box keeps billing whether or not anyone directs it. When the PC that directs
it shuts down or sleeps, or the session ends, nothing is left to stop it: one
ran ten hours that way. Vast has no idle timeout of its own, so
`scripts/cloud_watchdog.sh` runs on the box and stops it (`state: stopped`,
through Vast's API with the instance's own key):

- **after 30 minutes with no SSH connection and nothing running**: GPU
  utilisation under 5% and the container's CPU under a quarter of a core, or
- **after 6 hours with no SSH connection, busy or not**: a hung render.

An open SSH connection keeps the box up, and the `tail -F` on `run.log` holds
one open while you direct. sshd is set to drop a client that vanished (a PC that
lost power or slept) within three minutes, so that one stops counting. A render
already running finishes before the box stops.

Stopped, not destroyed: the disk and the job stay (billed for storage only),
and the box resumes where it was. Before it stops the box the watchdog checks
that the instance is `dub-anything/<slug>`: its label on Vast, or `DUB_LABEL`
when the instance key may not read the label. The key acts on that one
instance only, and the watchdog never prints it.

- **Starting it:** `--onstart` at rental, as above. `cloud_setup.sh` starts it
  too, for a box rented without that, and a second start leaves the running
  one be. Either prints `will stop instance <id> (<label>) when it is left
  alone`, or a warning with the reason it can't.
- **What it sees:** `bash /workspace/dub-anything/scripts/cloud_watchdog.sh status`;
  its log is `/workspace/watchdog.log`.
- **Leaving the box to work alone longer** (a long render overnight, on the
  user's say): hold it until a time, then it applies again:
  `date -d '+10 hours' +%s > /workspace/watchdog.hold`.
- **Waiting a long time with a connection open** (the user is away, and the
  watch on `run.log` keeps running): the watchdog can't tell. Stop the watch,
  or stop the box yourself after checking its label.

To resume a stopped box:

```bash
vastai show instances --label dub-anything/<slug>   # its status: stopped or exited
vastai start instance <id>                          # waits while the host's GPU is rented
vastai show instance <id> --raw                     # the SSH host and port may change
ssh -F <config> box 'tail -n 5 /workspace/watchdog.log'
ssh -F <config> box 'cd /workspace/dub-anything && source ~/.bashrc && vendor/VoiceStudio/.venv/bin/python scripts/backend.py start'
```

Then start `run --watch` as above. If the host's GPU stays rented to someone
else, Vast can still copy data off a stopped instance
([data movement](https://vast.ai/docs/gpu-instances/data-movement)); or start
over on another box from what you copied back.

When recovering a job on a different machine, verify the source and each
prepared clip against the saved split before using the existing timings.
Check the backend's source transcript too. Registering the media and stems
alone can leave the backend without any source segments. A translated
request can then be mistaken for the source and fail with
`409 dub_untranslated`. For a freshly restored part without a valid
transcript or dubbed tracks, import its saved source-language SRT through
VoiceStudio's `/dub/import-srt/{job_id}` endpoint before rendering. Keep
existing working tracks intact. Test a short part through export and QA
before releasing the remaining parts.

## Deliver and tear down

1. Before the box goes, run the checks that need its audio: `hearings.py` with
   `--levels` and `edges.py --outside` over the film's parts
   ([QA](directing/qa.md#read-the-hearings-beside-the-script)). Then
   download the video at `delivered.published.path` in the box's `job.json`
   to a temporary file in the local library folder, with
   `scripts/transfer.py get <that path> <temporary file> -F <config>` (a 1.8 GB
   film took under two minutes in six pieces). Verify its SHA-256 against
   the publication receipt and the local source against the recorded intake
   hash (`original_sha256`). For a new dub, atomically replace the local input
   with the verified download. If the extension changed, publish to the new
   name first, check its SHA-256 and recheck the input before removing it.
   Stop on a changed source or a conflicting destination. For a subtitles-only
   job or an older job without an intake hash, publish under the separate
   delivered name and verify any sidecar against its receipt.
2. Copy what the job keeps to `work/cloud/jobs/<slug>/` on your machine:
   `job.json`, `report.md`, `NOTES.md`, `voices.json`, `voices/`, `parts/`,
   `scratch/`, `bulk/logs/` and `bulk/split/parts.json`. The next episode casts
   from these, and the split manifest, which records the actual cut times, lets you
   [compare the mixes](directing/qa.md#compare-levels-in-the-finished-mix)
   after teardown.

   ```bash
   ssh -F <config> box 'cd /workspace/dub-anything && source ~/.bashrc && vendor/VoiceStudio/.venv/bin/python scripts/job_archive.py pack <slug>'
   scp -F <config> box:/workspace/dub-anything/work/jobs/<slug>/bulk/<slug>-archive.tar work/cloud/jobs/<slug>/scratch/
   python scripts/job_archive.py install <slug> work/cloud/jobs/<slug>/scratch/<slug>-archive.tar <the SHA-256 pack printed>
   ```

   Both ends check that the job is delivered and every part is final. Your
   `NOTES.md` and files in `scratch/` stay when the box has others by the same
   name; `install` lists them. Delete the archive once it is installed.
3. Check the box's label, then `vastai destroy instance <id> -y`, and confirm with
   `vastai show instances`. Without `-y` the CLI asks for confirmation and, with
   no one to answer, aborts. Everything `cleanup` would delete goes with the box.
4. Note the delivered path, its hash, the instance ID and what it cost in the
   job's `NOTES.md` (`vastai show invoices-v1 --charges -s <rental date> -e
   <the day after>`: the CLI fails on a start date given alone, and on
   Windows it needs `PYTHONIOENCODING=utf-8` and `--no-color` for its table).
