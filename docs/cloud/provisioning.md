# Provision a rented GPU

Read the [account, transfer and label rules](README.md) before renting.

## Choose and rent

`uv tool install vastai` installs the CLI. Searching works without the API key.

```bash
python scripts/cloud.py offers [--max-price 0.40]
python scripts/cloud.py rent <slug> <offer id> --max-price 0.40 --setup --eager-tts
```

- **Spec:** `offers` looks for one 24 GB card (RTX 3090 or 4090), a verified
  host, a driver with CUDA 12.8 or later, 8 or more vCPUs, 32 GB of RAM and a
  150 GB disk: room for the environments, the models and a film's working files.
- **Prices beyond the hourly rate:** disk and bandwidth vary many times over
  between hosts. A fresh box downloaded 26 GB for the actor's voice alone, and
  the American voice adds about 15 GB. Prefer hosts cheap on both.
- **Leave the offers marked `!`.** Their address is in another country than their
  listing, or can't reach Hugging Face (mainland China, Hong Kong). One listed in
  the United States was in mainland China behind a proxy: uploads at 1.2 MB/s, four
  seconds for every SSH command, Hugging Face at a fifth of the advertised speed.
- **Search again just before renting,** after the local intake (hash the source,
  skim it for whole blocks and text in the picture). In one ten-minute intake,
  three of the fourteen cheapest offers left and the new cheapest appeared. The
  cheapest are also the most contested: once, the two cheapest went within a
  minute of the search, and one that had stayed listed through both searches
  started at once. Don't wait for a better price: fifteen minutes save cents.

`rent` refuses an offer that is gone, dearer than `--max-price` or not where it is
listed, and destroys a box whose GPU another renter took first. It writes the SSH
settings, `work/cloud/<slug>/config`, with the hosts `box` (the direct port) and
`relay` (Vast's, for when that port times out). Cut short, the same command goes on
with the box the job has. With `--setup` it starts the [setup](#set-up-the-box) too:
follow `/workspace/setup.log`, whose last line is `exit 0`. From the command to a
working backend took 8 minutes on one box.

### Validate the hardware

`rent` tries the box out before anything goes up, and ends with exit code 3 when
Hugging Face or SSH is slow. A good box downloads at tens of megabytes a second and
answers in about a second. One that doesn't costs more in waiting than the minutes
already billed: destroy it and rent another.

- **Go by the cores it prints,** the container's quota. `nproc` shows the host's:
  one box showed 64 cores and ran on 8.8. The scripts size their pools to the quota
  (`dubbing/runtime/cpus.py`); a tool of your own needs telling. A container can also
  cap its threads (`cat /sys/fs/cgroup/pids.max`): a dozen scans started at once, each
  with a pool for 64 cores, hit a cap of 5,120 and died with "can't start new thread".
- **Don't count on the card's video encoder.** Many containers can't reach it, and
  `-e NVIDIA_DRIVER_CAPABILITIES=all` didn't change that on one RTX 3090 host. Then
  `media.py split` falls back to libx264 on those few cores: a two-hour film took 90
  minutes, the longest single step of the job. Prefer offers with more effective
  cores, and [direct while it splits](operations.md#split-scan-and-review).

## Set up the box

`scripts/cloud_setup.sh` follows [the setup guide](../setup/README.md)'s Linux path:
system packages, uv, the repo and the pinned VoiceStudio under
`/workspace/dub-anything`, the backend and the models, then pyannote. Each step skips
what is already done, so after a failure the same `rent` command starts it again.
`rent` sends your saved [model terms](README.md#what-the-user-does) and the commits GitHub
doesn't have. Later fixes go up with `cloud.py sync <slug> --code`.

- **`--eager-tts`** skips compilation when the speech model loads, for a job that
  alternates between preparation and short auditions. Leave it out for long
  uninterrupted renders, after comparing the warm speed
  ([cold starts](../directing/troubleshooting.md)). **`--american`** adds that voice.
- **When `apt` crawls,** switch the box to a country's mirror. On one box
  `archive.ubuntu.com` gave 0.2 MB/s, and a mirror finished every package in 46 s.
  Stop the setup, then run the `rent` command again:

  ```bash
  ssh -F <config> box "pkill -f '[c]loud_setup.sh'; pkill apt-get; sed -i 's|//archive.ubuntu.com|//pl.archive.ubuntu.com|' /etc/apt/sources.list"
  ```
- **A command sent over SSH** needs `source ~/.bashrc` first, for the model and token
  paths setup puts there. `cloud.py on` does that.

### Access to gated downloads

Setup can't download pyannote without a Hugging Face login, and says so in its log.
Give the box one of these, then run the `rent` command again:

- **The model from this machine.** Copy the three cache folders of a complete
  install into `/workspace/VoiceStudioData/models/`, with their snapshots, weights and
  revision markers: `models--pyannote--speaker-diarization-3.1`,
  `models--pyannote--segmentation-3.0` and
  `models--pyannote--wespeaker-voxceleb-resnet34-LM`. No login is needed.
- **The user's token,** with their permission, without opening or printing the file
  (`%USERPROFILE%\.cache\huggingface\token` on Windows):

  ```bash
  ssh -F <config> box 'mkdir -p -m 700 ~/.cache/huggingface'
  scp -F <config> ~/.cache/huggingface/token box:.cache/huggingface/token
  ```
- **A token the user types in** (a read token, answering `n` to the git-credential
  question):

  ```bash
  ssh -t -F <config> box /workspace/dub-anything/vendor/VoiceStudio/.venv/bin/hf auth login
  ```

The token goes with the box when it is destroyed. A read-only token kept for rented
boxes limits what a host could do with it meanwhile. The model-licence acknowledgements
stay the user's, as in [model setup](../setup/models.md): nothing renders until each
model the setup log names has their answer.

## By hand

What `rent --setup` does, for when it can't:

```bash
vastai search offers 'gpu_name=RTX_3090 num_gpus=1 verified=true rentable=true cuda_vers>=12.8 reliability>=0.98 cpu_cores_effective>=8 cpu_ram>=31 disk_space>=150 inet_down>=300 inet_up>=200 geolocation notin [CN,HK]' -o 'dph_total' --storage 150
vastai create instance <offer id> --image nvidia/cuda:12.8.1-runtime-ubuntu22.04 --disk 150 --ssh --direct \
  --label dub-anything/<slug> --env '-e DUB_LABEL=dub-anything/<slug>' --onstart scripts/cloud_onstart.sh
vastai show instance <id>      # until its status is "running"
vastai ssh-url <id>            # for a config file: HostName, Port, User root, ConnectionAttempts 4
scp -F <config> scripts/cloud_setup.sh work/cloud/model-terms.txt box:/workspace/
ssh -F <config> box 'setsid -f nohup bash /workspace/cloud_setup.sh > /workspace/setup.log 2>&1 < /dev/null'
```

- `create instance` answers with the new instance's ID (`new_contract`) and its own API
  key (`instance_api_key`). Print only the ID, and never write the key into notes or logs.
- An instance that stays `loading` with `intended_status: stopped` was never started:
  somebody else took the GPU. It bills for its disk: destroy it after checking its label.
- On Windows set `PYTHONUTF8=1`, or `vastai show instances` stops on a character the
  console's code page lacks.

Next, [run the job](operations.md).
