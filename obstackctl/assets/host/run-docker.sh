#!/usr/bin/env bash
# Run one Docker-supervised Bee on this host.
# Usage: sudo deploy/run-docker.sh --image IMAGE --config FILE
set -euo pipefail

IMAGE=${OBSTACK_BEE_IMAGE:-obstack-bee:latest}
NAME=${OBSTACK_BEE_NAME:-obstack-bee}
STATE=${OBSTACK_BEE_STATE:-/var/lib/obstack-bee}
MEMORY_MIB=${OBSTACK_BEE_MEMORY_MIB:-768}
[[ "$MEMORY_MIB" =~ ^[1-9][0-9]{2,3}$ ]] && (( MEMORY_MIB >= 768 && MEMORY_MIB <= 4096 )) || {
  echo 'OBSTACK_BEE_MEMORY_MIB must be in 768..=4096' >&2
  exit 2
}
memory_policy=()
MEMORY_RESERVATION_MIB=$((MEMORY_MIB - 128))
if [[ -n ${OBSTACK_BEE_MEMORY_HIGH_MIB:-} ]]; then
  high=$OBSTACK_BEE_MEMORY_HIGH_MIB
  [[ "$high" =~ ^[1-9][0-9]{2,3}$ ]] && (( high >= 256 && high < MEMORY_MIB )) || {
    echo 'OBSTACK_BEE_MEMORY_HIGH_MIB must be at least 256 and below the hard limit' >&2
    exit 2
  }
  MEMORY_RESERVATION_MIB=$((high - 128))
  high_bytes=$((high * 1024 * 1024))
  memory_policy=(--annotation "org.systemd.property.MemoryHigh=uint64 $high_bytes")
fi
CONFIG=""
LICENSE=""
IMAGE_TAR=""
SKIP_PREFLIGHT=0
VALIDATE_ONLY=0
WAIT_ENDPOINT=readyz
here=$(cd "$(dirname "$0")" && pwd)
while (( $# )); do
  case "$1" in
    --image|--config|--license|--name|--image-tar|--state)
      [[ $# -ge 2 ]] || { echo "missing value for $1" >&2; exit 2; }
      case "$1" in
        --image) IMAGE=$2 ;; --config) CONFIG=$2 ;; --license) LICENSE=$2 ;;
        --name) NAME=$2 ;; --image-tar) IMAGE_TAR=$2 ;; --state) STATE=$2 ;;
      esac
      shift ;;
    --image=*) IMAGE=${1#*=} ;; --config=*) CONFIG=${1#*=} ;;
    --license=*) LICENSE=${1#*=} ;; --name=*) NAME=${1#*=} ;;
    --image-tar=*) IMAGE_TAR=${1#*=} ;; --state=*) STATE=${1#*=} ;;
    --skip-preflight) SKIP_PREFLIGHT=1 ;;
    --validate-only) VALIDATE_ONLY=1 ;;
    --wait-live) WAIT_ENDPOINT=livez ;;
    -h|--help) sed -n '2,3p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

CONFIG=$(realpath "${CONFIG:-$here/../config/obstack-bee.yaml}")
[[ -f "$CONFIG" ]] || { echo "config not found: $CONFIG" >&2; exit 1; }
[[ "$STATE" = /* ]] || { echo "state must be an absolute host path" >&2; exit 1; }
(( SKIP_PREFLIGHT )) || "$here/preflight.sh"
if [[ -n "$IMAGE_TAR" ]]; then
  docker load -i "$IMAGE_TAR"
fi
# Resolve the tag once so validation and startup always use identical bytes.
IMAGE=$(docker image inspect --format '{{.Id}}' "$IMAGE")
if (( ${#memory_policy[@]} )); then
  actual=$(docker run --rm --runtime runc --network none --cgroupns private \
    --memory "${MEMORY_MIB}m" "${memory_policy[@]}" --entrypoint cat "$IMAGE" /sys/fs/cgroup/memory.high)
  [[ "$actual" == "$high_bytes" ]] || { echo "container memory.high is $actual, expected $high_bytes" >&2; exit 1; }
fi
license_enabled=$(docker run --rm --runtime runc --network none "$IMAGE" build-info | python3 -c 'import json,sys; print("true" if json.load(sys.stdin)["licman"] else "false")')
if [[ "$license_enabled" == true ]]; then
  LICENSE=$(realpath "${LICENSE:-/etc/obstack-bee/license.json}")
  [[ -f "$LICENSE" ]] || { echo "license not found: $LICENSE" >&2; exit 1; }
fi

mounts=(--mount "type=bind,src=$CONFIG,dst=/etc/obstack-bee/config.yaml,readonly")
effective=$(docker run --rm --runtime runc --network none --memory "${MEMORY_MIB}m" --env RUST_LOG=error "${mounts[@]}" "$IMAGE" \
  validate --config /etc/obstack-bee/config.yaml --print-effective-json)
listen=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["server"]["listen"])' <<<"$effective")
port=${listen##*:}
case "$listen" in
  0.0.0.0:*|127.0.0.1:*) health="http://127.0.0.1:$port" ;;
  '[::]:'*) health="http://[::1]:$port" ;;
  *) health="http://$listen" ;;
esac
(( VALIDATE_ONLY )) && exit 0

if systemctl is-active --quiet obstack-bee.service 2>/dev/null; then
  echo "stop obstack-bee.service before handing capture ownership to Docker" >&2
  exit 1
fi
kind=$(findmnt -n -T /sys/fs/bpf -o FSTYPE)
if [[ "$kind" != bpf ]]; then
  [[ "$kind" == sysfs ]] || { echo "/sys/fs/bpf is $kind, not bpffs" >&2; exit 1; }
  mount -t bpf -o rw,nosuid,nodev,noexec,relatime,mode=700 bpf /sys/fs/bpf
fi
kind=$(findmnt -n -T /sys/kernel/tracing -o FSTYPE)
if [[ "$kind" != tracefs ]]; then
  [[ "$kind" == sysfs ]] || { echo "/sys/kernel/tracing is $kind, not tracefs" >&2; exit 1; }
  mount -t tracefs -o nosuid,nodev,noexec tracefs /sys/kernel/tracing
fi
install -d -m 0700 "$STATE"

if docker inspect "$NAME" >/dev/null 2>&1; then
  docker stop --time 600 "$NAME" >/dev/null
  docker rm "$NAME" >/dev/null
fi

# /proc root traversal provides both the host ownership lock and confined
# writes to workload root filesystems. bpffs keeps pinned links across exits.
mounts+=(
  --mount type=bind,src=/proc,dst=/proc
  --mount type=bind,src=/sys/fs/cgroup,dst=/sys/fs/cgroup,readonly
  --mount type=bind,src=/sys/fs/bpf,dst=/sys/fs/bpf
  --mount type=bind,src=/sys/kernel/tracing,dst=/sys/kernel/tracing,readonly
  --mount "type=bind,src=$STATE,dst=/var/lib/obstack-bee"
)
if python3 -c 'import json,sys; t=json.load(sys.stdin)["topology"];sys.exit(t.get("eagle_socket")!="/run/eagle-infra-agent/context.sock" or t.get("eagle_token_file")!="/var/lib/eagle-infra-agent/producers/bee.token")' <<<"$effective"; then
  [[ -S /run/eagle-infra-agent/context.sock && -f /var/lib/eagle-infra-agent/producers/bee.token ]]
  mounts+=(--mount type=bind,src=/run/eagle-infra-agent,dst=/run/eagle-infra-agent,readonly
    --mount type=bind,src=/var/lib/eagle-infra-agent/producers/bee.token,dst=/var/lib/eagle-infra-agent/producers/bee.token,readonly)
fi
if [[ -S /var/run/docker.sock ]]; then
  mounts+=(--mount type=bind,src=/var/run/docker.sock,dst=/var/run/docker.sock,readonly)
fi
if [[ -f /etc/machine-id ]]; then
  mounts+=(--mount type=bind,src=/etc/machine-id,dst=/etc/machine-id,readonly)
fi
args=(run --config /etc/obstack-bee/config.yaml)
if [[ "$license_enabled" == true ]]; then
  # Licman refreshes the cache by renaming a sibling file over the activation.
  mounts+=(--mount "type=bind,src=$(dirname -- "$LICENSE"),dst=/run/obstack-bee-license")
  args+=(--license "/run/obstack-bee-license/$(basename -- "$LICENSE")")
fi

docker run -d --runtime runc --name "$NAME" --restart unless-stopped --stop-timeout 600 \
  --pid host --network host --cgroupns host --uts host \
  --privileged --security-opt apparmor=unconfined --security-opt seccomp=unconfined \
  --ulimit nofile=131072:131072 --ulimit memlock=-1:-1 \
  "${memory_policy[@]}" --memory-reservation "${MEMORY_RESERVATION_MIB}m" --memory "${MEMORY_MIB}m" --memory-swap "${MEMORY_MIB}m" --blkio-weight 10 \
  --log-driver json-file --log-opt max-size=10m --log-opt max-file=3 \
  --health-cmd "curl --noproxy '*' -fsS --max-time 5 $health/livez >/dev/null" \
  --health-interval 15s --health-timeout 6s --health-start-period 120s --health-retries 3 \
  "${mounts[@]}" "$IMAGE" "${args[@]}"

for _ in $(seq 1 300); do
  if curl --noproxy '*' -fsS --max-time 2 "$health/$WAIT_ENDPOINT" >/dev/null 2>&1; then
    echo "$NAME passed /$WAIT_ENDPOINT at $health (image $IMAGE)"
    exit 0
  fi
  if [[ $(docker inspect --format '{{.State.Running}} {{.RestartCount}}' "$NAME") != 'true 0' ]]; then
    break
  fi
  sleep 2
done
docker logs --tail 100 "$NAME" >&2
echo "$NAME failed readiness" >&2
exit 1
