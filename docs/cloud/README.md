# A rented GPU box

When the machine at hand has no suitable GPU, run the job on a rented Linux
NVIDIA box and direct it over SSH. Everything runs on the box: the scripts read
the backend's job folders directly, so the repo, VoiceStudio, the models and the
job all live there. Your machine keeps the library original, gets the delivered
file back, and keeps the job's notes, cast and scripts.

Checked on [Vast.ai](https://vast.ai) with a single RTX 3090 (December 2026).
A half-hour episode in the actor's voice, with signs, took 48 minutes of machine
work there and 2.3 billed hours with setup and directing: about $0.67 at
$0.26/hour. A 105-minute film of about 1,450 lines took 5.8 billed hours and $1.44:
every part was drafted 1.6 hours after renting, all but one had been rendered once
after 4, and the rest went into corrections. A 110-minute film of about 850 lines on an
RTX 3090 Ti took 4.5 hours and $1.36. The last 50 minutes were checks and repairs after the
first delivery. Directing is the bottleneck, and at that rate an idle hour costs
little, but a box nobody watches bills all night: rent it with the
[watchdog](recovery.md#if-you-go-away-the-watchdog). Another provider's Ubuntu box works
the same way from [setup](provisioning.md#set-up-the-box) on (without the watchdog, which uses Vast's
API).

While the box exists, the source video and the voice references sit on a
third party's hardware. Explain that access and agree on which materials may
be transferred before the rental. Include the source, dialogue, scripts, voice
samples, setup files and model caches as applicable.

## Rental workflow

1. Confirm access, consent, costs and [ownership](#label-every-box) below.
2. [Choose a verified host and provision the box](provisioning.md). Start its watchdog at rental.
3. [Run the job](operations.md). Keep the script and cast backed up as you go.
4. [Verify and bring the delivery home](operations.md#deliver-and-tear-down).
   Destroy only this job's labelled instance and confirm it is gone.

If SSH drops, the GPU becomes unavailable or a job needs to move, use
[watchdog and recovery](recovery.md).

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
- For pyannote, use the [installed model cache](provisioning.md#set-up-the-box)
  when available. If a download is needed, use an account that accepted the
  licenses (`hf auth login`). Get permission before transferring a token and
  follow the [gated download instructions](provisioning.md#access-to-gated-downloads).

## Label every box

The account may be shared with agents working on other projects, and
`vastai show instances` lists every box on it. The label says whose each is:

- **Label at rental:** `--label dub-anything/<slug>`, with the job's slug. For a
  box rented without one: `vastai label instance <id> dub-anything/<slug>`.
- **Act only on your own label.** `scripts/cloud.py box <slug>` finds yours, with its
  state, SSH address and cost so far. Never stop, reboot, relabel or destroy a box
  with another label or none (`--label ''` lists those). If one looks
  abandoned, tell the user rather than touching it.
- **Destroy by ID, after checking its label,** and destroy rather than stop when
  the job is done: a stopped box keeps billing for its disk and can lose its GPU
  to another renter.
- **Record the instance ID and label in the job's `NOTES.md`.** Vast's invoices
  (`vastai show invoices-v1 --charges`) name only the instance ID, so that
  record is how a charge is traced back to its job.
