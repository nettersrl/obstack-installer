#!/usr/bin/env bash
# Check that a host can actually run Obstack Bee, before anything is installed.
#
# Every requirement here fails at *attach* time rather than at start time if it
# is not met — the agent starts, loads, and then cannot instrument, which reads
# as "deployed and quiet" rather than as an error. Checking first turns each of
# those into a refusal with a reason.
#
# Sourced by install-systemd.sh and run-docker.sh, and useful on its own:
#
#   ./preflight.sh            # check this host
#   ./preflight.sh --quiet    # exit status only
set -uo pipefail

QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1

FAILURES=0
WARNINGS=0

say()  { [ "$QUIET" = 1 ] || printf '%s\n' "$*"; }
ok()   { [ "$QUIET" = 1 ] || printf '  ok       %s\n' "$*"; }
warn() { WARNINGS=$((WARNINGS + 1)); printf '  warn     %s\n' "$*" >&2; }
fail() { FAILURES=$((FAILURES + 1)); printf '  FAIL     %s\n' "$*" >&2; }

say "obstack-bee preflight on $(hostname)"

# --- architecture -----------------------------------------------------------
#
# The eBPF object is built for bpfel-unknown-none and the userspace binary for
# x86-64. There is no aarch64 build.
arch=$(uname -m)
case "$arch" in
  x86_64) ok "architecture $arch" ;;
  *)      fail "architecture $arch is not supported (x86-64 only)" ;;
esac

# --- kernel -----------------------------------------------------------------
#
# 7.0 is the floor the agent is tested against. Older kernels differ in
# cgroup_skb behaviour and in the uprobe/BPF features the async probes need, and
# the failure mode is partial instrumentation rather than a load error.
kernel=$(uname -r)
kmajor=${kernel%%.*}
krest=${kernel#*.}
kminor=${krest%%.*}
if [ "${kmajor:-0}" -gt 7 ] || { [ "${kmajor:-0}" -eq 7 ] && [ "${kminor:-0}" -ge 0 ]; }; then
  ok "kernel $kernel"
else
  fail "kernel $kernel is below the supported floor of 7.0"
fi

# --- cgroup v2 --------------------------------------------------------------
#
# The agent attaches two cgroup_skb programs to a cgroup v2 root. A hybrid or v1
# hierarchy has no such attach point.
if [ -f /sys/fs/cgroup/cgroup.controllers ]; then
  ok "cgroup v2 unified hierarchy at /sys/fs/cgroup"
elif [ -d /sys/fs/cgroup/unified ]; then
  fail "cgroup v1/hybrid hierarchy — the agent needs a unified (v2) mount"
else
  fail "no cgroup v2 hierarchy found at /sys/fs/cgroup"
fi

# --- BTF --------------------------------------------------------------------
#
# Kernel BTF is what lets one prebuilt object load across kernel revisions.
if [ -f /sys/kernel/btf/vmlinux ]; then
  ok "kernel BTF present"
else
  warn "no /sys/kernel/btf/vmlinux — program load may fail on this kernel"
fi

# --- privileges -------------------------------------------------------------
if [ "$(id -u)" -eq 0 ]; then
  ok "running as root"
else
  warn "not root — installation and attachment need root or the documented capability set"
fi

# --- file descriptors -------------------------------------------------------
#
# Every attached uprobe is a BPF-link file descriptor, and a supported Node
# process costs roughly 30 of them. The default limit of 1024 is exhausted by
# about 30 Node processes, and exhaustion is fatal: the agent logs EMFILE at
# ERROR and exits rather than instrumenting a subset silently.
# The *soft* limit is the one that binds. The agent raises RLIMIT_MEMLOCK for
# itself and deliberately never touches RLIMIT_NOFILE, so a host with a
# generous hard limit and the usual 1024 soft limit passes a hard-limit check
# and then dies with EMFILE on the thirty-somethingth Node process. Both are
# reported; only the soft one is a warning.
nofile_soft=$(ulimit -Sn 2>/dev/null || echo 0)
nofile_hard=$(ulimit -Hn 2>/dev/null || echo 0)
if [ "${nofile_soft:-0}" = "unlimited" ] || [ "${nofile_soft:-0}" -ge 131072 ] 2>/dev/null; then
  ok "soft nofile limit $nofile_soft (hard $nofile_hard)"
else
  warn "soft nofile limit $nofile_soft is below 131072 (hard $nofile_hard) — this is the limit that binds; raise LimitNOFILE or --ulimit nofile"
fi

# --- an agent already here --------------------------------------------------
#
# The diagnostics listener is the binding constraint on a redeploy: a previous
# agent holds 127.0.0.1:9400 until it has finished detaching its programs, which
# takes minutes on a busy host, and a replacement started before then crash-loops
# on "Address already in use".
port=${OBSTACK_BEE_DIAGNOSTICS_PORT:-9400}
if command -v ss >/dev/null 2>&1 && ss -lnt 2>/dev/null | grep -q "127.0.0.1:${port}\b"; then
  warn "127.0.0.1:${port} is already bound — an agent is running or still shutting down"
else
  ok "diagnostics port ${port} is free"
fi

# --- what will be observed --------------------------------------------------
if command -v docker >/dev/null 2>&1; then
  containers=$(docker ps -q 2>/dev/null | wc -l)
  ok "docker present, ${containers} running container(s)"
fi
# Node applications can replace their process title; executable links retain
# the interpreter name. A process may exit between enumeration and readlink.
nodes=$(printf '%s\0' /proc/[0-9]*/exe |
  xargs -0r sh -c 'find "$@" -maxdepth 0 \( -lname "*/node" -o -lname "*/nodejs" \
    -o -lname "*/node (deleted)" -o -lname "*/nodejs (deleted)" \) -printf . 2>/dev/null || :' sh |
  wc -c)
if [ "$nodes" -gt 0 ]; then
  ok "${nodes} visible process(es) running a Node executable"
fi

say ""
if [ "$FAILURES" -gt 0 ]; then
  say "preflight FAILED: ${FAILURES} blocking, ${WARNINGS} warning(s)"
  exit 1
fi
say "preflight passed${WARNINGS:+ with ${WARNINGS} warning(s)}"
exit 0
