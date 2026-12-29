# Provision a rented GPU

Read the [account, transfer and label rules](README.md) before renting.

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
  Europe, had its address in China as well. `scripts/cloud.py offers` runs the
  search below and looks up each offer's public address, marking with `!` the
  ones that are in another country than their listing or can't reach Hugging
  Face.

Search, then rent the offer you chose. `rent` does the rest of this page:

```bash
python scripts/cloud.py offers [--max-price 0.40]
python scripts/cloud.py rent <slug> <offer id> --max-price 0.40 --setup --eager-tts
```

It refuses an offer that is gone, dearer than `--max-price` or not where it is listed, and
a second box for the job. It makes an SSH key for the job, rents with the job's label
and the [watchdog](recovery.md#if-you-go-away-the-watchdog), destroys a box whose GPU another
renter took, writes `work/cloud/<slug>/config` with the hosts `box` and `relay`, and
measures what [Validate the hardware](#validate-the-hardware) asks for. A slow box ends with exit
code 3 and is left for you to judge. Cut short, the same command goes on with the box the job has. With `--setup` it starts the [setup](#set-up-the-box) detached with
the terms saved in `work/cloud/model-terms.txt`: follow `/workspace/setup.log`, whose last
line is `exit 0`. From the command to a working backend took 8 minutes on one box. By hand, the same goes:

```bash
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

### Validate the hardware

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
  scripts read the quota and size their pools to it (`dubbing/runtime/cpus.py`);
  a tool of your own needs telling. A container can also cap its threads
  (`cat /sys/fs/cgroup/pids.max`): a dozen scans started at once, each with a
  pool for 64 cores, hit a cap of 5,120 and died with "can't start new thread". The
  image's ffmpeg often can't reach the card's video encoder either: the container gets
  only the driver's compute and utility parts (`NVIDIA_DRIVER_CAPABILITIES`), so
  `media.py split` falls back to libx264 on those few cores. A two-hour film took 90
  minutes to split there, the longest single step of the job. Don't count on
  `-e NVIDIA_DRIVER_CAPABILITIES=all` in `create instance`'s `--env` to expose
  NVENC: tried on one RTX 3090 host, the encoder still wasn't available, while
  another encoded with NVENC on the image's own settings. Check
  a box with the probe `media.py split` runs, an `h264_nvenc` encode of a blank
  frame. Without it, prefer offers with more
  effective cores, and start on the parts while the split runs (see
  [Run the job on the box](operations.md#run-the-job-on-the-box)).

That image is a plain Ubuntu 22.04 with CUDA 12.8. `--onstart` gives the box a
startup script that starts the [watchdog](recovery.md#if-you-go-away-the-watchdog) at the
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

It follows [the setup guide](../setup/README.md)'s Linux path: system packages, uv, the repo and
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
compare warm throughput first. See [cold starts](../directing/troubleshooting.md).

### Use local changes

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

### Access to gated downloads

With no token file there, the user can type one in instead (a read token,
answering `n` to the git-credential question), then the script runs again:

```bash
ssh -t -F <config> box /workspace/dub-anything/vendor/VoiceStudio/.venv/bin/hf auth login
```

The token goes with the box when it is destroyed. A read-only token kept for
rented boxes limits what a host could do with it while the box exists. The
model-licence acknowledgements stay the user's, as in [model setup](../setup/models.md). `--accept-terms`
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

Next, [run the job](operations.md).
