#!/usr/bin/env bash
# Set up a rented Linux NVIDIA box (an Ubuntu image, running as root) for Dub
# Anything, following docs/setup/linux.md. See docs/cloud/README.md for rental
# and handover. Safe to re-run: each step skips what is done.
#
#   bash cloud_setup.sh              # actor's voice only
#   bash cloud_setup.sh --american   # also IndexTTS 2.5 + Chatterbox (~15 GB more)
#   bash cloud_setup.sh --eager-tts  # skip torch.compile on frequent cold starts
#   bash cloud_setup.sh --accept-terms k2-fsa/OmniVoice=v2:<fingerprint>
#     records the user's acceptance of a model's terms, only if the box shows
#     those exact terms (that fingerprint); pass it only when the user has said
#     yes to them for this box (docs/cloud/README.md, "What the user does").
#
# A complete pyannote model cache needs no token. For a gated download, see
# docs/cloud/provisioning.md. With permission, copy the read token file to
# ~/.cache/huggingface/token or have the user sign in:
#   /workspace/dub-anything/vendor/VoiceStudio/.venv/bin/hf auth login
# then run this script again to install and select it.
#
# It also starts cloud_watchdog.sh, which stops the box when nobody is connected
# and nothing runs, if the rental's startup script has not started it already.
#
# A user may save acceptance for subsequent rentals by copying their own
# model-terms.txt beside this script. See docs/cloud/README.md for its format.
set -euo pipefail

# Resolve the optional file beside the uploaded script before changing into
# the checkout. A relative invocation must never read terms from the checkout.
saved_terms="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)/model-terms.txt"

ROOT=${ROOT:-/workspace}
REPO_URL=${REPO_URL:-https://github.com/swax/dub-anything.git}
REPO=$ROOT/dub-anything
DATA=$ROOT/VoiceStudioData
API=http://127.0.0.1:3900
AMERICAN=0
EAGER_TTS=0
TERMS=()
while (($#)); do
  case $1 in
    --american) AMERICAN=1 ;;
    --eager-tts) EAGER_TTS=1 ;;
    --accept-terms)
      TERMS+=("${2:?--accept-terms needs <repo>=<fingerprint>}")
      shift
      ;;
    *)
      echo "unknown option: $1" >&2
      exit 2
      ;;
  esac
  shift
done

say() { printf '\n== %s\n' "$*"; }

# Every shell needs these, non-interactive ssh commands included, so they go
# above .bashrc's "not interactive: return" guard.
# HF_TOKEN_PATH: the backend keeps its Hugging Face home under the data folder,
# so without it the backend can't see `hf auth login`'s token and gated pyannote
# fails with 401.
ENV_LINE="export HF_TOKEN_PATH=\$HOME/.cache/huggingface/token OMNIVOICE_DATA_DIR=$DATA/data OMNIVOICE_CACHE_DIR=$DATA/models PATH=\$HOME/.local/bin:\$PATH"
touch ~/.bashrc
if ! grep -qF "OMNIVOICE_DATA_DIR=$DATA/data" ~/.bashrc; then
  { echo "$ENV_LINE"; cat ~/.bashrc; } > ~/.bashrc.new && mv ~/.bashrc.new ~/.bashrc
fi
eval "$ENV_LINE"
mkdir -p "$DATA/data" "$DATA/models"
[[ -f $HF_TOKEN_PATH ]] && chmod 600 "$HF_TOKEN_PATH"

say "GPU"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
df -h "$ROOT" | tail -1

say "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git ffmpeg psmisc build-essential fonts-noto-cjk curl ca-certificates tmux > /dev/null
command -v uv > /dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh

say "Dub Anything and the pinned VoiceStudio"
[[ -d $REPO/.git ]] || git clone "$REPO_URL" "$REPO"
cd "$REPO"
git pull --ff-only
git config core.hooksPath .githooks
git config blame.ignoreRevsFile .git-blame-ignore-revs

say "Watchdog: stops this box when it is left alone (docs/cloud/README.md)"
bash scripts/cloud_watchdog.sh

say "Python environments"
uv python install 3.12
"$(uv python find 3.12)" scripts/setup.py
PY=$REPO/vendor/VoiceStudio/.venv/bin/python
"$PY" -c "import torch; assert torch.cuda.is_available(), 'CUDA not available'; print('torch', torch.__version__, torch.cuda.get_device_name(0))"

say "Backend"
"$PY" scripts/backend.py start
curl -fsS "$API/health"; echo

if (( EAGER_TTS )); then
  # The backend persists this preference across automatic restarts. It takes
  # effect on the next model load and does not interrupt a running render.
  curl -fsS -X PUT "$API/api/settings/perf/torch-compile-disabled" \
    -H 'Content-Type: application/json' -d '{"enabled":true}' | "$PY" -c '
import json, sys
if json.load(sys.stdin).get("enabled") is not True:
    sys.exit("VoiceStudio did not confirm eager execution")
print("Eager execution selected for the next model load")'
fi

post() { curl -fsS -X POST "$API$1" -H 'Content-Type: application/json' ${2:+-d "$2"}; echo; }
wait_models() {
  while curl -fsS "$API/models/install/status" | grep -q '"downloading"'; do sleep 20; done
  curl -fsS "$API/models/install/status"; echo
}

say "Models (~6 GB)"
# audio.cpp (Sortformer, optional; 4.9 GB) is left out: its runtime failed its
# self-check on the nvidia/cuda:12.8.1-runtime-ubuntu22.04 image (exit code
# 127, December 2026), and pyannote does the diarisation.
for r in k2-fsa/OmniVoice Systran/faster-whisper-large-v3; do
  post /models/install "{\"repo_id\":\"$r\"}"
done
wait_models
du -sh "$DATA"/models/models--* || true

say "pyannote"
pyannote_installed() {
  curl -fsS "$API/engines/diarisation" | "$PY" -c '
import json, sys
options = json.load(sys.stdin)["options"]
sys.exit(0 if any(o["id"] == "pyannote" and o["installed"] for o in options) else 1)'
}
if ! pyannote_installed && "$REPO/vendor/VoiceStudio/.venv/bin/hf" auth whoami > /dev/null 2>&1; then
  post /models/install '{"repo_id":"pyannote/speaker-diarization-3.1"}'
  wait_models
fi
if pyannote_installed; then
  # The audio.cpp bundle can switch diarisation to Sortformer: select pyannote
  # again, and keep large-v3 across restarts. The profile takes a tier for TTS
  # and ASR only ("applicable_families"): one for diarisation is refused with
  # 409, and pyannote stays selected without it.
  post /engines/diarisation/select '{"engine_id":"pyannote"}'
  curl -fsS -X PUT "$API/api/settings/performance-profile" -H 'Content-Type: application/json' \
    -d '{"tier":"quality","family":"asr"}' > /dev/null && echo "ASR profile: quality"
else
  echo "The pyannote bundle is incomplete. Restore the installed model caches or use"
  echo "a Hugging Face login with access to pyannote (docs/cloud/README.md), then rerun setup."
fi

if (( AMERICAN )); then
  say "American voice: IndexTTS 2.5 and Chatterbox"
  post /engines/sidecar/indextts2/install
  while curl -fsS "$API/engines/sidecar/indextts2/install/status" | grep -qE '"(running|installing|downloading|pending)"'; do sleep 30; done
  curl -fsS "$API/engines/sidecar/indextts2/install/status"; echo
  [[ -d vendor/chatterbox ]] || git clone --depth 1 https://github.com/resemble-ai/chatterbox vendor/chatterbox
fi

say "Model terms"
# This optional file comes from the directing machine. Keep it out of Git.
if [[ -f $saved_terms ]]; then
  while IFS= read -r item || [[ -n $item ]]; do
    item=${item%$'\r'}
    [[ -z $item || $item == \#* ]] && continue
    if [[ ! $item =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+=v[0-9]+:[0-9a-f]{64}$ ]]; then
      echo "Invalid model terms entry in $saved_terms" >&2
      exit 2
    fi
    TERMS+=("$item")
  done < "$saved_terms"
fi
# Each model the backend marks "required" needs the user's acceptance on this
# box before it renders. Record only the exact terms the user said yes to: a
# fingerprint that differs means the terms changed, so show them again first.
for item in ${TERMS[@]+"${TERMS[@]}"}; do
  repo=${item%%=*} fingerprint=${item#*=}
  state=$(curl -fsS "$API/models/licenses/acceptance/$repo")
  if grep -q '"state":"accepted"' <<< "$state"; then
    echo "$repo: already accepted"
  elif grep -qF "\"fingerprint\":\"$fingerprint\"" <<< "$state"; then
    post /models/licenses/accept "{\"repo_id\":\"$repo\",\"fingerprint\":\"$fingerprint\",\"accepted\":true}" > /dev/null
    echo "$repo: accepted (the user's answer, these exact terms)"
  else
    echo "$repo: NOT accepted: its terms on this box differ from $fingerprint; show the user the new terms"
  fi
done
RENDERS_WITH=(k2-fsa/OmniVoice)  # the actor's voice
for repo in "${RENDERS_WITH[@]}"; do
  curl -fsS "$API/models/licenses/acceptance/$repo" | grep -q '"state":"accepted"\|"state":"not_required"' ||
    echo "$repo still needs the user's acceptance before anything renders (docs/cloud/README.md)"
done

say "Done"
"$PY" scripts/backend.py status
df -h "$ROOT" | tail -1
