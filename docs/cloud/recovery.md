# Watchdog and recovery

[Check the label](README.md#label-every-box) before changing an instance. [Return to the run](operations.md).

## If you go away: the watchdog

A box keeps billing whether or not anyone directs it. When the PC that directs
it shuts down or sleeps, or the session ends, nothing is left to stop it: one
ran ten hours that way. Vast has no idle timeout of its own, so
`scripts/cloud_watchdog.sh` runs on the box and stops it (`state: stopped`,
through Vast's API with the instance's own key):

- **after 30 minutes with no SSH connection and nothing running**: GPU
  utilisation under 5% and the container's CPU under a quarter of a core, or
- **after 6 hours with no SSH connection, busy or not**: a hung render.

An open SSH connection keeps the box up, and the `tail -F` on the runner's log
holds one open while you direct. sshd is set to drop a client that vanished (a PC that
lost power or slept) within three minutes, so that one stops counting. A render
already running finishes before the box stops.

Stopped, not destroyed: the disk and the job stay (billed for storage only),
and the box resumes where it was. Before it stops the box the watchdog checks
that the instance is `dub-anything/<slug>`: its label on Vast, or `DUB_LABEL`
when the instance key may not read the label. The key acts on that one
instance only, and the watchdog never prints it.

- **Starting it:** `cloud.py rent` has it start at every boot, and `cloud_setup.sh`
  starts it on a box rented without that. A second start leaves the running one be.
  Either prints `will stop instance <id> (<label>) when it is left alone`, or a
  warning with the reason it can't.
- **What it sees:** `bash /workspace/dub-anything/scripts/cloud_watchdog.sh status`;
  its log is `/workspace/watchdog.log`.
- **Leaving the box to work alone longer** (a long render overnight, on the
  user's say): hold it until a time, then it applies again:
  `date -d '+10 hours' +%s > /workspace/watchdog.hold`.
- **Waiting a long time with a connection open** (the user is away, and the
  watch on the log keeps running): the watchdog can't tell. Stop the watch,
  or stop the box yourself after checking its label.

## Resume a stopped instance

```bash
python scripts/cloud.py box <slug>       # its ID and state: stopped or exited
vastai start instance <id>               # waits while the host's GPU is rented
python scripts/cloud.py rent <slug> <id> --max-price <the same>   # rents nothing: writes the config again, as the address may change
ssh -F <config> box 'tail -n 5 /workspace/watchdog.log'
python scripts/cloud.py on -F <config> scripts/backend.py start
```

Then start [`run --watch`](operations.md#run-the-job-on-the-box). If the host's GPU stays rented to someone
else, Vast can still copy data off a stopped instance
([data movement](https://vast.ai/docs/gpu-instances/data-movement)); or start
over on another box from what you copied back.

## The GPU stops answering

A host's driver can fail under a running box. `nvidia-smi` still lists the card, but every new
program gets CUDA error 999 and opening `/dev/nvidia-uvm` gives `Input/output error`.
Separation and Whisper then go on on the CPU without a word, about ten times slower, so look
here when a step takes minutes instead of seconds. Nothing inside the container repairs it:

1. Label the box `dub-anything/<slug>-old` and rename its folder in `work/cloud/` to match.
2. [Rent another](provisioning.md) for the same slug.
3. With both backends stopped, `rsync` the job folder, VoiceStudio's `data` folder and the input in
   `/workspace/videos` from the old box to the new one. Without the input everything runs until the last
   step, and then the finished film cannot be published.
4. Check `dub_anything.py status <slug>` and the source's hash there, then destroy the old box.

## Recover on another machine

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
