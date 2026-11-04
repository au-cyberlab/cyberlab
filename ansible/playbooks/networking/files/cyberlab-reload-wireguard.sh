#!/bin/bash
set -euo pipefail

INTERFACE="wg0"
FRAGMENT_DIR="/etc/cyberlab/wireguard/fragments"
CONFIG_FILE="/etc/wireguard/${INTERFACE}.conf"
LOCK_FILE="/run/cyberlab-wireguard.lock"

exec 9>"$LOCK_FILE"
flock 9

if [ ! -f "$FRAGMENT_DIR/00-interface.conf" ]; then
  exit 0
fi

TMP_DIR=$(mktemp -d /tmp/cyberlab-${INTERFACE}.XXXXXX)
TMP_CONFIG="${TMP_DIR}/${INTERFACE}.conf"
BACKUP_CONFIG=""
cleanup() {
  rm -rf "$TMP_DIR"
  if [ -n "$BACKUP_CONFIG" ]; then
    rm -f "$BACKUP_CONFIG"
  fi
}
trap cleanup EXIT

cat "$FRAGMENT_DIR"/*.conf > "$TMP_CONFIG"
chmod 600 "$TMP_CONFIG"
chown root:root "$TMP_CONFIG"

# Validate WireGuard device configuration before touching the active config.
wg-quick strip "$TMP_CONFIG" >/dev/null

desired_address=$(awk -F= '/^[[:space:]]*Address[[:space:]]*=/{gsub(/[[:space:]]/, "", $2); split($2, addresses, ","); print addresses[1]; exit}' "$TMP_CONFIG")

if [ -f "$CONFIG_FILE" ]; then
  BACKUP_CONFIG=$(mktemp /tmp/cyberlab-${INTERFACE}.conf.backup.XXXXXX)
  cp -a "$CONFIG_FILE" "$BACKUP_CONFIG"
fi

install -m 600 -o root -g root "$TMP_CONFIG" "$CONFIG_FILE"

interface_exists() {
  ip link show "$INTERFACE" >/dev/null 2>&1
}

interface_has_desired_address() {
  if [ -z "$desired_address" ]; then
    return 0
  fi
  ip -o addr show dev "$INTERFACE" | awk '{print $4}' | grep -Fx "$desired_address" >/dev/null 2>&1
}

restore_previous_config() {
  if [ -z "$BACKUP_CONFIG" ]; then
    return 1
  fi

  echo "Restoring previous WireGuard config after reload failure"
  install -m 600 -o root -g root "$BACKUP_CONFIG" "$CONFIG_FILE"
  wg-quick down "$INTERFACE" 2>/dev/null || ip link delete "$INTERFACE" 2>/dev/null || true
  wg-quick up "$INTERFACE" || true
}

controlled_restart() {
  echo "WireGuard interface-level configuration changed; restarting ${INTERFACE}"
  wg-quick down "$INTERFACE" 2>/dev/null || ip link delete "$INTERFACE" 2>/dev/null || true

  if wg-quick up "$INTERFACE"; then
    return 0
  fi

  restore_previous_config
  return 1
}

if interface_exists; then
  if interface_has_desired_address; then
    # Apply peer/key/listen-port changes without dropping existing VPN sessions.
    if ! wg syncconf "$INTERFACE" <(wg-quick strip "$CONFIG_FILE"); then
      restore_previous_config
      exit 1
    fi
  else
    # Address changes are managed by wg-quick, not wg syncconf.
    controlled_restart
  fi
else
  if ! wg-quick up "$INTERFACE"; then
    restore_previous_config
    exit 1
  fi
fi

systemctl enable "wg-quick@${INTERFACE}"

