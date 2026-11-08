#!/data/data/com.termux/files/usr/bin/bash
# Run wifit3 on the plugged-in USB Wi-Fi adapter.
#
#   ~/run_wifit3.sh                 pick the adapter from termux-usb -l and start
#   ~/run_wifit3.sh /dev/bus/usb/.. force one device
#   ~/run_wifit3.sh --print         print the device that would be used
#
# With one numeric argument this is the child termux-usb runs: the grant's fd.
set -euo pipefail

REPO="${WIFIT3_REPO:-$HOME/wifit3}"

if [[ $# -eq 1 && "$1" =~ ^[0-9]+$ ]]; then
    cd "$REPO" || exit 1
    exec uv run --no-dev python3 -u -c \
        "import sys; import usb_patch; sys.argv = sys.argv[:1]; from wifit3.__main__ import main; main()" \
        "$1"
fi

if ! command -v termux-usb >/dev/null 2>&1; then
    printf 'termux-usb not found: pkg install termux-api (and install the Termux:API app)\n' >&2
    exit 1
fi

device="${WIFIT3_USB:-}"
print_only=0
for arg in "$@"; do
    case "$arg" in
        --print) print_only=1 ;;
        -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        /dev/*) device="$arg" ;;
        *) printf 'unknown argument: %s (try --help)\n' "$arg" >&2; exit 2 ;;
    esac
done

if [[ -z "$device" ]]; then
    mapfile -t devices < <(termux-usb -l 2>/dev/null | grep -o '/dev/bus/usb/[0-9][0-9]*/[0-9][0-9]*' || true)
    case "${#devices[@]}" in
        0)
            printf 'No USB device found. Plug the adapter in, wait a moment, and rerun.\n' >&2
            exit 1
            ;;
        1) device="${devices[0]}" ;;
        *)
            printf 'Multiple USB devices found:\n' >&2
            printf '  %s\n' "${devices[@]}" >&2
            printf 'Pick one: %s <device>\n' "$0" >&2
            exit 1
            ;;
    esac
fi

if [[ "$print_only" == 1 ]]; then
    printf '%s\n' "$device"
    exit 0
fi

printf 'Starting wifit3 on %s\n' "$device"
export WIFIT3_USB_NODE="$device"
exec termux-usb -r -e "$(readlink -f "$0")" "$device"
