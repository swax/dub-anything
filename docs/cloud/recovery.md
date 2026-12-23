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

An open SSH connection keeps the box up, and the `tail -F` on `run.log` holds
one open while you direct. sshd is set to drop a client that vanished (a PC that
lost power or slept) within three minutes, so that one stops counting. A render
already running finishes before the box stops.

Stopped, not destroyed: the disk and the job stay (billed for storage only),
and the box resumes where it was. Before it stops the box the watchdog checks
that the instance is `dub-anything/<slug>`: its label on Vast, or `DUB_LABEL`
when the instance key may not read the label. The key acts on that one
instance only, and the watchdog never prints it.

- **Starting it:** `--onstart` at rental, as in [provisioning](provisioning.md). `cloud_setup.sh` starts it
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

## Resume a stopped instance

To resume a stopped box:

```bash
vastai show instances --label dub-anything/<slug>   # its status: stopped or exited
vastai start instance <id>                          # waits while the host's GPU is rented
vastai show instance <id> --raw                     # the SSH host and port may change
ssh -F <config> box 'tail -n 5 /workspace/watchdog.log'
ssh -F <config> box 'cd /workspace/dub-anything && source ~/.bashrc && vendor/VoiceStudio/.venv/bin/python scripts/backend.py start'
```

Then start [`run --watch`](operations.md#run-the-job-on-the-box). If the host's GPU stays rented to someone
else, Vast can still copy data off a stopped instance
([data movement](https://vast.ai/docs/gpu-instances/data-movement)); or start
over on another box from what you copied back.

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
