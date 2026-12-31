#!/usr/bin/env bash
# Emulate latency, jitter and loss on the lab interface only.
# Usage: sudo testbed/netem.sh set <interface> [delay] [jitter] [loss] | show <interface> | reset <interface>
# Run it on both machines: each side delays only what it sends, so 10 ms on each gives a 20 ms round trip.
set -euo pipefail
action="${1:?set, show or reset}"
interface="${2:?interface name}"
if ip route show default | grep -qw "dev ${interface}"; then
  echo "refused: ${interface} carries the default route, so it is the NAT adapter" >&2
  exit 1
fi
case "$action" in
  set) tc qdisc replace dev "$interface" root netem delay "${3:-10ms}" "${4:-1ms}" loss "${5:-0.1%}" ;;
  show) ;;
  reset) tc qdisc del dev "$interface" root 2>/dev/null || true ;;
  *) echo "unknown action: $action" >&2; exit 2 ;;
esac
tc qdisc show dev "$interface"
