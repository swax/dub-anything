#!/usr/bin/env bash
# Dead man's switch for a rented Vast.ai box (docs/cloud/recovery.md). It stops the box,
# keeping its disk, when nobody has been connected and nothing has run for a
# while: a box whose director went away (a PC shut down or asleep, a session
# that ended) stops billing for its GPU, and the job on it survives.
#
#   bash cloud_watchdog.sh          start it in the background (a second start
#                                   leaves the running one be)
#   bash cloud_watchdog.sh status   what it sees now, and the end of its log
#   bash cloud_watchdog.sh step     one check, as the loop makes every minute
#
# Rent the box with cloud_onstart.sh as its startup script, which starts this
# at the first boot and after every restart:
#   vastai create instance ... --label dub-anything/<slug> \
#     --env '-e DUB_LABEL=dub-anything/<slug>' --onstart scripts/cloud_onstart.sh
# cloud_setup.sh starts it too, for a box rented without that.
#
# It stops the box when
#   - no SSH connection has been open, and neither the GPU nor the CPU has been
#     busy, for WATCHDOG_IDLE seconds (30 minutes), or
#   - no SSH connection has been open for WATCHDOG_ALONE seconds (6 hours),
#     busy or not: a render that hangs.
# An open connection keeps the box running. To leave it working with nobody
# connected for longer, hold it until a time (seconds since the epoch):
#   date -d '+10 hours' +%s > /workspace/watchdog.hold
#
# Stopping uses the instance's own key (CONTAINER_API_KEY), which acts on this
# instance only, and only after checking that the instance is a dub-anything
# rental: its label on Vast, or the DUB_LABEL it was rented with when the key
# may not read the label. The key is never printed.

# A startup script may be run with sh: go on in bash.
if [ -z "${BASH_VERSION:-}" ]; then exec bash "$0" "$@"; fi
set -uo pipefail

DIR=${WATCHDOG_DIR:-/workspace}            # log, hold file, pid and state
ROOT=${WATCHDOG_ROOT:-}                    # prefix for /proc and /sys (tests)
IDLE=${WATCHDOG_IDLE:-1800}                # seconds alone and quiet before a stop
ALONE=${WATCHDOG_ALONE:-21600}             # seconds alone before a stop, busy or not
POLL=${WATCHDOG_POLL:-60}                  # seconds between checks
GPU_MIN=${WATCHDOG_GPU_MIN:-5}             # % utilisation that counts as busy
CPU_MIN=${WATCHDOG_CPU_MIN:-250000}        # CPU microseconds per second (a quarter core)
SSH_PORT=${WATCHDOG_SSH_PORT:-22}          # sshd's port inside the container
RETRY=${WATCHDOG_RETRY:-300}               # seconds between stop requests
API=${WATCHDOG_API:-https://console.vast.ai/api/v0}
NVSMI=${WATCHDOG_NVIDIA_SMI:-nvidia-smi}
CURL=${WATCHDOG_CURL:-curl}

LOG=$DIR/watchdog.log
HOLD=$DIR/watchdog.hold
PIDFILE=$DIR/.watchdog.pid
STATE=$DIR/.watchdog.state
BODY=$DIR/.watchdog.body

now() { echo "${WATCHDOG_NOW:-$(date +%s)}"; }
log() { printf '[%s] %s\n' "$(date -u -d "@$(now)" '+%F %T UTC' 2>/dev/null || now)" "$*" >> "$LOG"; }
ago() { printf '%dh%02dm' $(($1 / 3600)) $(($1 % 3600 / 60)); }

# A variable of the container's own environment: Vast gives it to the startup
# script, but an SSH session on a plain image only sees it through PID 1.
container_var() {
  local value=${!1:-}
  if [[ -z $value && -r $ROOT/proc/1/environ ]]; then
    value=$(tr '\0' '\n' < "$ROOT/proc/1/environ" | sed -n "s/^$1=//p" | head -n 1)
  fi
  printf '%s' "$value"
}

# Established TCP connections to sshd, from the container's own network.
ssh_connections() {
  local port
  port=$(printf ':%04X' "$SSH_PORT")
  cat "$ROOT/proc/net/tcp" "$ROOT/proc/net/tcp6" 2>/dev/null |
    awk -v p="$port" '$4 == "01" && substr($2, length($2) - 4) == p { n++ } END { print n + 0 }'
}

# 1 when a GPU is at GPU_MIN % or more, 0 when none is, ? without nvidia-smi.
gpu_busy() {
  local out
  out=$("$NVSMI" --query-gpu=utilization.gpu --format=csv,noheader,nounits 2> /dev/null) || {
    echo '?'
    return
  }
  awk -v t="$GPU_MIN" '$1 + 0 >= t { b = 1 } END { print b + 0 }' <<< "$out"
}

# The container's CPU time in microseconds, from its cgroup (v2, then v1).
cpu_usec() {
  local f=$ROOT/sys/fs/cgroup/cpu.stat
  if [[ -r $f ]]; then
    awk '$1 == "usage_usec" { print $2; exit }' "$f"
    return
  fi
  for f in "$ROOT/sys/fs/cgroup/cpuacct/cpuacct.usage" "$ROOT/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage"; do
    if [[ -r $f ]]; then
      echo $(($(< "$f") / 1000))
      return
    fi
  done
}

load_state() {
  started='' last_attended='' last_busy='' cpu_prev='' cpu_at='' last_request='' was_ssh='' last_note='' held_note=''
  # shellcheck disable=SC1090  # written only by save_state below
  [[ -f $STATE ]] && . "$STATE"
}

save_state() {
  printf 'started=%s\nlast_attended=%s\nlast_busy=%s\ncpu_prev=%s\ncpu_at=%s\nlast_request=%s\nwas_ssh=%s\nlast_note=%s\nheld_note=%s\n' \
    "$started" "$last_attended" "$last_busy" "$cpu_prev" "$cpu_at" "$last_request" "$was_ssh" "$last_note" "$held_note" \
    > "$STATE.$BASHPID" && mv -f "$STATE.$BASHPID" "$STATE"
}

# api METHOD URL [JSON]: prints the HTTP status, with the reply in $BODY. The
# key goes to curl on stdin, never on its command line.
api() {
  local args=(-sS --max-time 20 -X "$1" -o "$BODY" -w '%{http_code}' -H @-)
  [[ -n ${3:-} ]] && args+=(-H 'Content-Type: application/json' --data "$3")
  "$CURL" "${args[@]}" "$2" <<< "Authorization: Bearer $KEY" 2>> "$LOG" || true
}

label_ok() {  # label_ok LABEL WHERE
  local expected
  expected=$(container_var DUB_LABEL)
  if [[ $1 != dub-anything/?* ]]; then
    log "cannot stop the box: $2 is '${1:-none}', not a dub-anything/<slug> label"
    return 1
  fi
  if [[ -n $expected && $1 != "$expected" ]]; then
    log "cannot stop the box: $2 is '$1', but it was rented as '$expected'"
    return 1
  fi
}

# Sets ID, KEY and LABEL once the instance proves to be a dub-anything rental;
# otherwise logs why not and fails.
identify() {
  local code
  ID=$(container_var CONTAINER_ID)
  KEY=$(container_var CONTAINER_API_KEY)
  LABEL=''
  if [[ -z $ID || -z $KEY ]]; then
    log "cannot stop the box: CONTAINER_ID or CONTAINER_API_KEY is missing (not a Vast instance?)"
    return 1
  fi
  (umask 077 && : > "$BODY")
  code=$(api GET "$API/instances/$ID/?owner=me")
  if [[ $code == 200 ]]; then
    if ! grep -Eq "\"id\": *$ID([,}]|[[:space:]])" "$BODY"; then
      rm -f "$BODY"
      log "cannot stop the box: Vast's record is not instance $ID"
      return 1
    fi
    LABEL=$(grep -Eo '"label": *"[^"]*"' "$BODY" | head -n 1 | sed -E 's/^"label": *"(.*)"$/\1/; s#\\/#/#g')
    rm -f "$BODY"
    label_ok "$LABEL" "its label on Vast"
  elif [[ $code == 401 || $code == 403 ]]; then
    rm -f "$BODY"
    LABEL=$(container_var DUB_LABEL)
    label_ok "$LABEL" "DUB_LABEL (the key may not read the label)"
  else
    rm -f "$BODY"
    log "could not read instance $ID from Vast (HTTP $code); trying again later"
    return 1
  fi
}

request_stop() {  # request_stop REASON
  local code
  identify || return 1
  if [[ -n ${WATCHDOG_DRY_RUN:-} ]]; then
    log "dry run: would stop instance $ID ($LABEL): $1"
    return 0
  fi
  code=$(api PUT "$API/instances/$ID/" '{"state":"stopped"}')
  if [[ $code == 200 ]]; then
    log "stopping instance $ID ($LABEL): $1. Its disk stays; vastai start instance $ID resumes it."
  else
    log "stop request for instance $ID failed (HTTP $code) $(grep -Eo '"msg": *"[^"]*"' "$BODY" 2> /dev/null | head -n 1)"
  fi
  rm -f "$BODY"
}

step() {
  local t ssh gpu cpu rate=-1 busy=0 alone quiet reason='' hold
  t=$(now)
  load_state
  [[ -z $started ]] && started=$t last_attended=$t last_busy=$t last_request=0 last_note=$t held_note=0
  ssh=$(ssh_connections)
  gpu=$(gpu_busy)
  cpu=$(cpu_usec)
  if [[ -n $cpu && -n $cpu_prev && -n $cpu_at ]] && ((t > cpu_at)); then
    rate=$(((cpu - cpu_prev) / (t - cpu_at)))
  fi
  [[ -n $cpu ]] && cpu_prev=$cpu cpu_at=$t
  if [[ $gpu == 1 ]] || ((rate >= CPU_MIN)); then busy=1; fi
  ((ssh > 0)) && last_attended=$t
  ((busy)) && last_busy=$t
  if [[ $((ssh > 0)) != "${was_ssh:-}" ]]; then
    if ((ssh > 0)); then log "SSH: $ssh connection(s)"; else log "SSH: none open"; fi
    was_ssh=$((ssh > 0))
  fi
  alone=$((t - last_attended))
  quiet=$((t - (last_busy > last_attended ? last_busy : last_attended)))
  if ((alone >= ALONE)); then
    reason="no SSH connection for $(ago "$alone")"
  elif ((quiet >= IDLE)); then
    reason="no SSH connection and nothing running for $(ago "$quiet")"
  fi
  hold=$(cat "$HOLD" 2> /dev/null)
  if [[ -n $reason && $hold =~ ^[0-9]+$ ]] && ((hold > t)); then
    if ((t - held_note >= 3600)); then
      log "held until $(date -u -d "@$hold" '+%F %T UTC' 2> /dev/null || echo "$hold"): $reason"
      held_note=$t
    fi
  elif [[ -n $reason ]] && ((t - last_request >= RETRY)); then
    last_request=$t
    save_state
    request_stop "$reason"
  elif ((t - last_note >= 3600)); then
    log "SSH $ssh, GPU busy $gpu, CPU $((rate < 0 ? 0 : rate / 1000)) ms/s; alone $(ago "$alone"), quiet $(ago "$quiet")"
    last_note=$t
  fi
  save_state
}

# Have sshd drop a connection whose client went away (a PC that lost power or
# went to sleep) within minutes, so it stops counting as someone connected.
sshd_keepalive() {
  local conf=${WATCHDOG_SSHD_CONFIG:-/etc/ssh/sshd_config} pid
  [[ -w $conf ]] || return 0
  grep -Eqi '^[[:space:]]*ClientAliveInterval' "$conf" && return 0
  cp "$conf" "$conf.watchdog-orig"
  {
    printf '# Drop connections whose client went away (dub-anything cloud_watchdog.sh).\n'
    printf 'ClientAliveInterval 60\nClientAliveCountMax 3\n'
    cat "$conf.watchdog-orig"
  } > "$conf"
  if command -v sshd > /dev/null && ! sshd -t -f "$conf" 2>> "$LOG"; then
    cat "$conf.watchdog-orig" > "$conf"
    log "sshd refused the keepalive settings; left its config as it was"
    return 0
  fi
  pid=$(cat "$ROOT/run/sshd.pid" 2> /dev/null)
  if [[ -z $pid ]]; then
    for p in "$ROOT"/proc/[0-9]*; do
      [[ $(tr '\0' ' ' 2> /dev/null < "$p/cmdline") =~ ^(/usr/sbin/sshd|sshd:\ /usr/sbin/sshd.*\[listener\]) ]] &&
        pid=${p##*/} && break
    done
  fi
  if [[ -n $pid ]] && kill -HUP "$pid" 2> /dev/null; then
    log "sshd drops a vanished client after 3 minutes now"
  else
    log "set sshd's keepalive, but found no sshd to reload: it applies from its next start"
  fi
}

proc_start() { sed 's/.*) //' "$ROOT/proc/$1/stat" 2> /dev/null | cut -d ' ' -f 20; }

running() {
  local pid start
  [[ -r $PIDFILE ]] && read -r pid start < "$PIDFILE" || return 1
  [[ -n $pid ]] && kill -0 "$pid" 2> /dev/null && [[ $(proc_start "$pid") == "$start" ]]
}

start() {
  mkdir -p "$DIR"
  if running; then
    echo "watchdog already running (pid $(cut -d ' ' -f 1 "$PIDFILE")); log: $LOG"
    return 0
  fi
  rm -f "$STATE"  # a fresh grace period after every boot
  command -v "$CURL" > /dev/null || log "WARNING: $CURL is missing, so the box cannot stop itself"
  sshd_keepalive
  # Check now, so a box that could not stop itself says so at setup.
  if identify; then
    msg="will stop instance $ID ($LABEL) when it is left alone"
  else
    msg="WARNING: this box cannot stop itself yet ($(tail -n 1 "$LOG"))"
  fi
  log "$msg"
  echo "$msg"
  (
    trap '' HUP
    exec < /dev/null >> "$LOG" 2>&1
    log "started: stops the box after $(ago "$IDLE") alone and quiet, or $(ago "$ALONE") alone"
    while :; do
      step
      sleep "$POLL"
    done
  ) &
  # Written here rather than by the loop, so a start right after this one sees it.
  echo "$! $(proc_start $!)" > "$PIDFILE"
  disown
  echo "watchdog started (pid $!); log: $LOG"
}

status() {
  local t ssh gpu
  t=$(now)
  load_state
  if running; then echo "running (pid $(cut -d ' ' -f 1 "$PIDFILE"))"; else echo "NOT running"; fi
  ssh=$(ssh_connections)
  gpu=$("$NVSMI" --query-gpu=utilization.gpu --format=csv,noheader,nounits 2> /dev/null | tr '\n' ' ')
  echo "SSH connections: $ssh; GPU utilisation: ${gpu:-unknown}%"
  if [[ -n $started ]]; then
    echo "alone for $(ago $((t - last_attended))), quiet for $(ago $((t - (last_busy > last_attended ? last_busy : last_attended))))"
  fi
  echo "stops after $(ago "$IDLE") alone and quiet, or $(ago "$ALONE") alone"
  [[ -f $HOLD ]] && echo "hold until: $(cat "$HOLD")"
  tail -n 8 "$LOG" 2> /dev/null || true
}

mkdir -p "$DIR"
case ${1:-start} in
  start) start ;;
  step) step ;;
  status) status ;;
  *)
    echo "usage: $0 [start|status|step]" >&2
    exit 2
    ;;
esac
