# CLAUDE.md

This file provides guidance to coding agents when working with code in this repository.

## Session Cheatsheet

- **Code style**: Outside of `chips/`, comments/docstrings only on public APIs, 2 line maximum (a ceiling not a quota). Don't paper over bad code with a comment: Precise and accurate naming avoids the need for comments (modules, classes, methods and variables).
- **Naming modules/classes/methods/variables**: "Intention-revealing, exact names" applies everywhere. Examples: `array` of `devices` instead of a `pool` of `cards`, `device` instead of `radio`, `sink` or `aggregator` instead of `picture` or `airspace`.
- **Human-facing docs** (any non-chipset `.md`): agents may edit them; say so in the hand-off so a human reviews the wording.
- **Planning docs** (NOT auto-loaded, open as needed): `docs/planning/FEATURES.md`, `docs/planning/BUGS.md`, `docs/SUPPORTED-HARDWARE.md` (+ the grading process: `docs/GRADING.md`).
- **Porting a driver, or editing `src/wifit3/chips/`**: read `docs/porting/METHODOLOGY.md` completely before starting; `chips/` code follows its "Code style in `chips/`", not the code style above.

## Commands

This repo uses **`uv`** for env management. Always run Python via `uv run` (or `.venv\Scripts\python.exe`).

```bash
# Install (editable, with dev deps)
uv sync --group dev               # preferred; or: pip install -e ".[dev]"

# Run
uv run wifit3                     # or: uv run python -m wifit3

# Tests
uv run pytest                          # all tests except tests/chips/
uv run pytest tests/chips/             # driver tests
uv run pytest tests/chips/ar9271_v2/   # single module
uv run pytest tests/wlan/test_parser.py::test_wlan_frame_parser_extracts_ssid

# Lint (lint only: NEVER format)
uv run ruff check src/

# Type check (the directories in pyproject.toml's [tool.ty.src] include)
uv run ty check

# Textual live dev (hot-reload)
uv run textual run --dev wifit3.ui.app:WifiteApp
```

Tests require no hardware: all USB interactions are mocked via `pytest-mock`. `asyncio_mode = "auto"` is set globally, so async tests require no decorator.

**Never run `ruff format`.**

### Termux / unrooted Android (local shim, not upstream)

`usb_patch.py` (repo root) is a local launcher shim: Android denies libusb enumeration and
`libusb_open`, so it wraps the single fd `termux-usb` grants and registers a `UsbBackend`
through `set_usb_backend_factory()`. It is imported before `wifit3.__main__.main()`.

```bash
~/run_wifit3.sh                 # picks the adapter from termux-usb -l and starts
~/run_wifit3.sh --print         # show the device it would use
~/run_wifit3.sh /dev/bus/usb/001/002   # force one device
```

`~/run_wifit3.sh` is dual-mode: run with no arguments it lists devices with `termux-usb -l`,
picks the only one (or demands an explicit path when several are plugged), exports
`WIFIT3_USB_NODE`, and re-execs itself through `termux-usb -r -e`. The child invocation gets the
granted fd as its only numeric argument and runs:
`cd ~/wifit3 && uv run --no-dev python3 -u -c "import sys; import usb_patch; sys.argv = sys.argv[:1];
from wifit3.__main__ import main; main()" <fd>`. Android's SELinux blocks `/sys/bus/usb/*/*`,
so VID:PID filtering before the grant is not possible: one device is automatic, several need a path.

`uv sync --no-dev` is required on Termux (pyinstaller needs `ldd`); `[tool.uv] override-dependencies`
excludes `libusb-package` on Android. Verify the transport with a live bring-up, not just import:
`manager.devices()` → `manager.wlan_iface()` → `await iface.connect()`.

RTL8822BU RX gotcha: the WiFi bulk-IN is the one on the same interface as the bulk-OUT
(`0x84`/`0x05` on interface 2), not the first bulk-IN in the config (`0x82`, interface 0's
Bluetooth HCI). `Rtl8822buTransport._bulk_in_ep` picks the paired endpoint; regression test in
`tests/chips/rtl8822bu_dkms/test_transport.py`.

GitHub fork: https://github.com/quaxicron0/wifite3-termux (user quaxicron0); `gh auth login`
device flow is used because Termux has no browser integration for gh.

Phone TUI (Termux, ~50x22): Scanner uses `-tiny` < 54 cols, `-short` < 30 rows; the filter bar
drops the silenced checkbox in `-tiny` and all controls fit one row, `#system-log` is 5 rows on
`-short`. The Vault drawer stacks (`#vault-main` vertical) with an 8-row AP table strip and the
rest for the item panel; `Button.tool-btn` is a 2x2 grid in `-tiny` (Hashcat / CPU Crack /
Hashtopolis / PIN 8).

`PIN_CRACK` (`vault/tools/pin_crack.py`) is a phone tool: 6 threads (~2.4k PMK/s, 8-digit space
≈ 11.6 h), checkpointed to `<captures_dir>/<capture stem>.pin8` and resumed by a new job for the
same capture. `quick_start` on the tool means the Vault button queues it with no modal (and
refuses a duplicate while one is queued/running). No hashcat on Termux: GPU cracking is a PC
mask run (`hashcat -m 22000 -a 3 <file.hc22000> ?d?d?d?d?d?d?d?d`), logged on launch.

## Architecture Overview

Wifit3 is a userland 802.11 auditing tool. It communicates directly with USB wireless devices via **PyUSB**.
The TUI is built on **Textual**.

### Where things live

Not a clean top-to-bottom stack (the real flow is more tangled), but the points of interest.

**Core engine**: generic and wifit3-agnostic, meant to be split out into a separate `wifit3-drivers`
package. Not off-limits, but changes here stay generic: no imports from the app layer (`ui/`, `id/`,
`vault/`, `persist/`, `campaigns/`), no wifit3 UI or product concepts.

```
dot11/   pure 802.11 / WSC spec: frame parsing and building, no device or asyncio
device/  DeviceManager + the VID:PID map (USB scan, VID:PID → driver, read WITHOUT importing the
         driver), DeviceWatch (plug-in / un-plug callbacks)
wlan/    WlanInterface (802.11 abstraction: channel hopping, AP/Client registry)
chips/   driver.py is the Driver ABC; one dir per chip subclasses it
```

**App layer**: wifit3 itself, built on the core engine.

```
ui/      Textual screens (Splash → Scanner → Focus); WifiteApp holds the DeviceManager + active interface
models/  project-wide dataclasses: AccessPoint, Client, DeviceID (DeviceID is also used by the core engine)
campaigns/ AutoDeauth, PMKID harvest, WPS PIN, WEP/Replay, EvilTwin
vault/   cracking-tool jobs: VaultManager + tools/ (hashcat)
persist/ Config (TOML), capture history, pcap / vault storage
id/      OUI → vendor lookup, device and client fingerprinting
crack/   offline crypto: WPA PSK, WEP, handshake checks, hc22000 format
setup/   per-OS privileged device setup (udev/modprobe, WinUSB) behind the splash's Install button
```

```
A chip dir (chips/<chipset>/) is typically shaped:
  __init__.py       SUPPORTED_IDS + import_driver (the VID:PID list, read without importing driver.py)
  driver.py         subclasses the Driver ABC; declares SUPPORTED_CHANNELS
  transport.py      raw USB read/write (control transfers + bulk I/O)
  firmware.py       firmware upload
  constants.py      register addresses, command IDs, magic bytes
  mac.py / phy.py   MAC / BB / RF / EFUSE port from kernel C
  chan.py / fifo.py channel tune, set_channel, FIFO partitioning
  rx.py / tx.py     RX descriptor decode + frame iter / TX descriptor build + bulk-OUT
```

Not every chip uses every module; add modules as the chip's protocol needs them.

### TUI Screens

- **SplashView** — USB device discovery, driver progress, interface selection
- **ScannerView** — Live AP table; triggers channel hopping; leads to FocusViewV2
- **FocusViewV2** — Single-AP focus view

`app.py`'s global `Button { min-width: 12; margin-right: 1 }` outranks every widget's `DEFAULT_CSS`.
Override it from the screen's `CSS` attribute (it competes on specificity), not by adding rules to `app.py`.
