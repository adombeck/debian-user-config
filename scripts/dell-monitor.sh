# shellcheck shell=bash
# Shared by the scripts which control the Dell U2722DE via DDC/CI.

# The monitor's video inputs
# shellcheck disable=SC2034 # used by the scripts which source this file
USB_C=0x1b
# shellcheck disable=SC2034
HDMI=0x11

# Shared by all my scripts which display notifications, so that they replace
# each other's notifications.
NOTIFICATION_ID_FILE="/run/user/$(id -u)/notification-id"

notify() {
  local id=0
  if [ -s "$NOTIFICATION_ID_FILE" ]; then
    id="$(< "$NOTIFICATION_ID_FILE")"
  fi
  # A failing notification must not keep the monitor from being controlled
  notify-send --transient --print-id --replace-id="$id" "$@" > "$NOTIFICATION_ID_FILE" || true
}

# Hide the notification which notify showed last
close_notification() {
  local id
  id="$(< "$NOTIFICATION_ID_FILE")" || return 0
  gdbus call --session --dest org.freedesktop.Notifications \
    --object-path /org/freedesktop/Notifications \
    --method org.freedesktop.Notifications.CloseNotification "$id" > /dev/null || true
}

# Searching all I2C buses for the monitor takes about a second per command, so
# talk to its bus directly if we can find it.
monitor() {
  local connector bus
  connector="$(own_connector)" || connector=
  bus="$(compgen -G "$connector/i2c-*" | head -n1)" || bus=
  if [ -n "$bus" ]; then
    ddcutil --bus "${bus##*/i2c-}" --skip-ddc-checks "$@"
  else
    ddcutil --model 'DELL U2722DE' "$@"
  fi
}

# Print the low byte of a VCP value, e.g. 0x21
get() {
  local output value
  output="$(monitor --terse getvcp "$1")" || { echo >&2 "$output"; return 1; }
  # ddcutil can print warnings to stdout, so only look at the VCP line
  value="$(awk '$1 == "VCP" { print $NF }' <<< "$output")"
  if [[ "$value" != x* ]]; then
    echo >&2 "Could not read VCP $1: $output"
    return 1
  fi
  echo "0$value"
}

set_value() {
  local output
  # The monitor is busy while it changes the layout, so reading the value back
  # fails now and then.
  output="$(monitor setvcp "$@" --noverify)" || { echo >&2 "$output"; return 1; }
}

# Set a value and wait until the monitor reports it. The monitor is busy for a
# while after it changes the input or the layout, and ignores commands then.
#
# Every DDC command goes through the GPU's I2C engine while the monitor retrains
# its video link. Sending one every 0.2 s for the whole time flooded amdgpu with
# warnings and ended in a frozen desktop. So check quickly once, because the
# monitor often accepts the value right away, and then back off. Send the value
# again only every few checks, and only read it in between.
set_value_confirmed() {
  local i delay want
  want="$(printf '0x%02x' "$2")"
  for ((i = 0; i < 16; i++)); do
    if ((i % 4 == 0)); then
      set_value "$@" 2> /dev/null || true
    fi
    # About 10 s in total
    if ((i == 0)); then delay=0.1; else delay=0.5; fi
    sleep "$delay"
    if [ "$(get "$1" 2> /dev/null)" = "$want" ]; then
      return 0
    fi
  done
  echo >&2 "The monitor didn't accept VCP $1 $2"
  return 1
}

# Print the sysfs directory of the connector which the monitor is connected to
own_connector() {
  local connector
  for connector in /sys/class/drm/card*-*; do
    if grep -qa 'DELL U2722DE' "$connector/edid"; then
      echo "$connector"
      return
    fi
  done
  return 1
}

# Print the monitor input which this laptop is connected to
own_input() {
  local connector
  connector="$(own_connector)" || return 1
  if [[ "$connector" == *HDMI* ]]; then
    echo "$HDMI"
  else
    echo "$USB_C"
  fi
}

# Exit with a notification if the monitor isn't connected. Also notify about
# any later failure, because nobody sees the errors of a keyboard shortcut.
require_monitor() {
  # Two scripts talking to the monitor at once, e.g. from a double-pressed
  # shortcut, would also hammer the I2C bus, and the second toggle would undo
  # the first. The lock is released when the script exits.
  exec 9> "/run/user/$(id -u)/dell-monitor.lock"
  flock -n 9 || exit 0
  if ! own_input > /dev/null; then
    notify "Monitor not connected" "The Dell U2722DE isn't connected to this laptop."
    exit 1
  fi
  set -E
  trap 'notify "Could not control the monitor" "Check that the Dell U2722DE is on and that DDC/CI is enabled in its menu."' ERR
}
