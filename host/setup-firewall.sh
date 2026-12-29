#!/usr/bin/env bash
set -euo pipefail

NET_NAME="${SANDBOX_NET:-study_sandbox_net}"
BRIDGE_NAME="${SANDBOX_BRIDGE:-br-study-sbx}"
SUBNET="${SANDBOX_SUBNET:-172.30.0.0/24}"

STRICT_NET_NAME="${SANDBOX_RESTRICTED_NET:-study_sandbox_restricted_net}"
# Linux interface names (IFNAMSIZ - 1) must be <= 15 characters.
STRICT_BRIDGE_NAME="${SANDBOX_RESTRICTED_BRIDGE:-br-sbx-strict}"
STRICT_SUBNET="${SANDBOX_RESTRICTED_SUBNET:-172.31.0.0/24}"
PROXY_PORT_RANGE="${SANDBOX_PROXY_PORT_RANGE:-38100:38199}"

ensure_docker_network() {
  local net="$1" bridge="$2" subnet="$3" internal="$4"
  if [ "${#bridge}" -gt 15 ]; then
    echo "ERROR: Bridge name '$bridge' (${#bridge} chars) exceeds Linux's 15-character interface name limit." >&2
    exit 1
  fi
  if docker network inspect "$net" >/dev/null 2>&1; then
    local actual_bridge actual_icc
    actual_bridge="$(docker network inspect -f '{{index .Options "com.docker.network.bridge.name"}}' "$net" 2>/dev/null || true)"
    actual_icc="$(docker network inspect -f '{{index .Options "com.docker.network.bridge.enable_icc"}}' "$net" 2>/dev/null || true)"
    if [ "$actual_bridge" != "$bridge" ]; then
      echo "ERROR: Docker network '$net' uses bridge '$actual_bridge' instead of expected '$bridge'." >&2
      echo "Recreate '$net' (docker network rm $net) and re-run this script so firewall rules match." >&2
      exit 1
    fi
    if [ "$actual_icc" != "false" ]; then
      echo "WARNING: Docker network '$net' does not have enable_icc=false (got '$actual_icc')." >&2
    fi
  else
    local extra_args=()
    if [ "$internal" = "1" ]; then
      extra_args+=(--internal)
    fi
    docker network create \
      --driver bridge \
      "${extra_args[@]}" \
      --opt "com.docker.network.bridge.name=$bridge" \
      --opt "com.docker.network.bridge.enable_icc=false" \
      --subnet "$subnet" \
      "$net"
  fi
}

ensure_rule() {
  local tool="$1" chain="$2"; shift 2
  if ! "$tool" -C "$chain" "$@" 2>/dev/null; then
    "$tool" -I "$chain" 1 "$@"
  fi
}

rebuild_input_chain() {
  local tool="$1" chain="$2" bridge="$3" allow_proxy_ports="$4"
  "$tool" -N "$chain" 2>/dev/null || true
  "$tool" -F "$chain"
  "$tool" -A "$chain" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  if [ -n "$allow_proxy_ports" ]; then
    "$tool" -A "$chain" -p tcp --dport "$allow_proxy_ports" -j ACCEPT
  fi
  "$tool" -A "$chain" -j DROP
  ensure_rule "$tool" INPUT -i "$bridge" -j "$chain"
}

# 1. Open sandbox bridge (blocks GCE metadata, RFC1918, CGNAT, loopback, and host services)
ensure_docker_network "$NET_NAME" "$BRIDGE_NAME" "$SUBNET" "0"

for cidr in 169.254.0.0/16 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 127.0.0.0/8 0.0.0.0/8; do
  ensure_rule iptables DOCKER-USER -i "$BRIDGE_NAME" -d "$cidr" -j DROP
done
rebuild_input_chain iptables TOOLBOX-SBX-INPUT "$BRIDGE_NAME" ""

# 2. Restricted internal sandbox bridge (zero direct internet; host input allowed ONLY on egress proxy ports)
ensure_docker_network "$STRICT_NET_NAME" "$STRICT_BRIDGE_NAME" "$STRICT_SUBNET" "1"
rebuild_input_chain iptables TOOLBOX-SBX-STRICT-IN "$STRICT_BRIDGE_NAME" "$PROXY_PORT_RANGE"

# 3. IPv6 parity when ip6tables is available on host
if command -v ip6tables >/dev/null 2>&1; then
  for cidr6 in ::1/128 fe80::/10 fc00::/7; do
    ensure_rule ip6tables DOCKER-USER -i "$BRIDGE_NAME" -d "$cidr6" -j DROP 2>/dev/null || true
  done
  rebuild_input_chain ip6tables TOOLBOX-SBX-INPUT "$BRIDGE_NAME" "" 2>/dev/null || true
  rebuild_input_chain ip6tables TOOLBOX-SBX-STRICT-IN "$STRICT_BRIDGE_NAME" "$PROXY_PORT_RANGE" 2>/dev/null || true
fi

echo "Sandbox networks $NET_NAME ($BRIDGE_NAME) and $STRICT_NET_NAME ($STRICT_BRIDGE_NAME) firewall active."
