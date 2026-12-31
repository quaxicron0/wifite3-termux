# wifit3-termux

Run [wifit3](https://github.com/derv82/wifit3) — a standalone USB Wi-Fi auditor — on an
**unrooted Android phone** through Termux. No root, no custom kernel, no `aircrack-ng`:
the 802.11 stack is pure Python and talks to the adapter over USB.

> **Hardware is required.** You need a supported USB Wi-Fi adapter plugged in over
> OTG. Verified on this fork: **Realtek RTL8822BU / RTL8822BU-DKMS** (0bda:b82c,
> AC1300 dual-band). Other chipsets are in progress; see
> [`docs/SUPPORTED-HARDWARE.md`](docs/SUPPORTED-HARDWARE.md).

---

## What you need

| | |
|---|---|
| Phone | Android 7+ (no root), USB-C or micro-USB **OTG** support |
| Adapter | A supported USB Wi-Fi card (RTL8822BU works today) |
| Apps | **Termux** and **Termux:API** — install both from [F-Droid](https://f-droid.org/packages/com.termux/) (the Play Store builds are outdated) |
| Cable | USB OTG adapter/cable for your phone |

Termux:API is what lets Termux open the USB device and ask Android for permission.

---

## Install

```bash
pkg update
pkg install -y git python uv termux-api
```

Get the code and its Python environment:

```bash
git clone https://github.com/quaxicron0/wifite3-termux.git ~/wifit3
cd ~/wifit3
uv sync --no-dev
```

`--no-dev` is required on Termux: the dev set pulls PyInstaller, which needs `ldd`.

Install the launcher (it wraps the device in the file descriptor Android grants):

```bash
cp ~/wifit3/termux/run_wifit3.sh ~/run_wifit3.sh
chmod +x ~/run_wifit3.sh
```

If you cloned somewhere else, point the launcher at it:

```bash
export WIFIT3_REPO=$HOME/wifite3-termux
```

---

## Run

Plug the adapter in through OTG, then:

```bash
~/run_wifit3.sh
```

Android shows a **"Allow Termux to access this USB device?"** dialog the first time —
tap **OK**. The dialog comes back after you unplug and replug the adapter.

Useful launcher options:

```bash
~/run_wifit3.sh --print                    # show the device it would use
~/run_wifit3.sh /dev/bus/usb/001/004       # force one device (several plugged in)
```

Press **START** on the splash screen. The splash brings the card up and starts
channel hopping; the scanner then lists every access point around you.

---

## Using it

### Scanner

| Key | Action |
|---|---|
| `f` / `/` | filter by SSID, BSSID or filename |
| `e` | encryption filter (WPA2, WPA3, WEP, open…) |
| `c` | channel filter |
| `p` | signal filter |
| `s` / `o` | cycle sort column / direction |
| `l` | show or hide the log |
| `Enter` | open the highlighted AP (Focus view) |
| `v` | Vault |
| `q` | quit |

On a phone the table keeps the four columns that matter — **SSID, CH, POWER,
ENCRYPT** — and the status bar shows adapter, channel and packet counts.

### Focus view (one AP)

Campaign keys are listed in the footer, including:

| Key | Action |
|---|---|
| `d` | deauth + capture a WPA/WPA2 handshake |
| `p` | PMKID harvest |
| `i` | WPS PIN recovery |
| `c` | ChopChop (WEP) |
| `h` | decloak hidden SSIDs |
| `w` | WPS PushButton capture |
| `s` | silence / unsilence this AP |
| `Esc` | back to the scanner |

Captures are written to the app's `captures/` directory and also appear in the Vault.

### Vault (`v`)

One row per AP, with its keys, captures and cracking tools. On a phone the AP list is a
short strip on top and the AP's own panel fills the rest.

**Cracking tools** (buttons under *UNCRACKED*):

| Tool | What it does |
|---|---|
| **CPU Crack** | built-in cracker: wordlists, default password list, SSID-derived guesses |
| **Hashcat** | hands the job to a `hashcat` binary (set its path in Preferences) |
| **Hashtopolis** | sends the job to a Hashtopolis server (a PC or rig doing the work) |
| **PIN 8** | one press: tries every **8-digit numeric** WPA password |

### PIN 8 (numeric password brute force)

Many routers ship with an 8-digit numeric Wi-Fi password. **PIN 8** tries the whole
`00000000`–`99999999` keyspace on the ticked capture:

- 6 threads, about **2,400 keys/s** on a typical phone → the full space takes **~11.6 hours**.
- **Resumable:** stop it, close the app, come back later and press **PIN 8** again — it
  continues from the saved checkpoint (`<capture>.pin8`).
- Pause / Resume / Stop from the job pane; progress and ETA are shown while it runs.
- It only works if the password really is 8 digits — it is not a WPS PIN attack.

**Faster on a PC.** The same keyspace on a GPU takes minutes. The app logs the exact
command when the job starts:

```bash
hashcat -m 22000 -a 3 capture.hc22000 ?d?d?d?d?d?d?d?d
```

`-D 1,2` lets hashcat use the CPU as a second OpenCL device alongside the GPU (small gain);
the GPU is what makes the difference.

---

## Troubleshooting

**`termux-usb: command not found`**
Install both `termux-api` (`pkg install termux-api`) and the **Termux:API** app from F-Droid.

**"No USB device found"**
Check OTG support, replug the adapter, then `termux-usb -l`. Exactly one device is picked
automatically; with several, pass the path to the script.

**`No such device` / permission errors on `/dev/bus/usb/...`**
This is normal on Android — libusb cannot enumerate devices directly. Always start through
`~/run_wifit3.sh`, which runs the app inside the `termux-usb` grant.

**`CANNOT LINK EXECUTABLE "apt": cannot locate symbol ... __hash_memory ...`**
A Python package overwrote Termux's `libc++`. Restore the real one, then use `pkg` again:

```bash
cd $TMPDIR
curl -sSL -o libcxx.deb https://packages-cf.termux.dev/apt/termux-main/pool/main/libc/libc++/libc++_30_aarch64.deb
dpkg -i libcxx.deb
apt --version
```

**`gh auth login` cannot open a browser**
Termux has no browser integration. `gh` prints a one-time code and
<https://github.com/login/device>; open that URL on any device and enter the code.

**The TUI looks cramped**
It is built for a ~50-column terminal. If yours is narrower, rotate the phone or shrink
the Termux font a notch; the scanner switches to its compact layout below 54 columns and
its short layout below 30 rows.

---

## How it fits together

- `usb_patch.py` — Termux shim: wraps the `termux-usb` file descriptor in a `UsbBackend`
  so the app can talk to the adapter without root.
- `termux/run_wifit3.sh` — launcher: picks the device, re-execs itself through `termux-usb`.
- `src/wifit3/` — the app. `chips/` holds one driver per chipset (RTL8822BU first),
  `ui/` the Textual screens, `vault/` the cracking jobs.
- `TASK.md` — this fork's working notes.

Full project documentation lives in the [upstream wifit3 README](https://github.com/derv82/wifit3#readme)
and [`docs/`](docs/).

---

## Credits and license

Fork of [derv82/wifit3](https://github.com/derv82/wifit3). Termux support, the RTL8822BU
driver fixes, the phone layout and the PIN 8 tool live in this repository.
Licensed under the **GNU General Public License v2.0** — see [`LICENSE`](LICENSE).

Only audit networks you own or have written permission to test.

---

## Additions in this fork (v0.9.1-based)

- **`~/w.sh`** — keyboard-aware launcher: reads `/dev/tty` via `stty size`, exports exact
  `COLUMNS`/`LINES` so the TUI never clips corners when the soft keyboard opens.
  Options: `--size COLSxROWS`, `--print`, `--pentest`.
- **`p` PENTEST (main scanner)** — live round-robin channel-batched rough deauth for ALL
  nearby PSK APs, with PMKID fallback for clientless APs; rebuilds the AP list every round
  so new APs/channels join automatically. Two-press authorized-use guard, `p` again stops.
  Power filter moved to `P`.
- **`k` Crack All** — one staged CPU crack job for ALL uncracked captures: small common
  list + SSID split/rule candidates across every AP first, then medium and big wordlists
  for whatever remains.
- **Live status strip** — card/channel/AP/client/capture counts, active crack rate + cores
  + ETA, and battery/temperature on Android.
- **Smarter SSID rules** — splits `Joe Doe` into `joe`, `doe`, `joedoe`, `joe_doe`, `doe_joe`
  etc. with suffixes/numbers and 58 hashcat `best66` mangling rules.
- **Multi-core cracking** — `CpuCrackTool` and `PinCrackTool` use all big + LITTLE + prime
  cores with dynamic work claiming and `hashlib.pbkdf2_hmac` (GIL-free).
- **Staged wordlists** (`wordlists/`, gitignored): `wpa-top4800.txt`,
  `probable-top12000.txt`, `pwdb-top100k.txt`, `pwdb-top1m.txt`, `rockyou.txt.gz`
  (plain or gzipped), appended in order at the end of the crack queue.
- **Hashcat rule files** (`wordlists/rules/`): `best66.rule`, `leetspeak.rule`,
  `specific.rule`, `rockyou-30000.rule`, `generated2.rule`, `dive.rule`, etc.;
  `src/wifit3/crack/rules.py` implements the compatible subset in Python.

## USB auto-reconnect (Termux:API)
`termux/usb_watch.py` polls `termux-usb -l` every 0.5 s alongside the device watch.
If the adapter is unplugged and replugged (or Android revokes the USB grant), it
requests a fresh grant through `termux-usb -r -e termux/usb_grant_holder.sh`, dups
the fd into the running app, reinstalls the `usb_patch` backend, and clears the
adapter-lost modal automatically - no restart needed.

## PENTEST authorization
Pressing `p` opens an explicit authorization modal (START PENTEST / Cancel) before
mass deauth begins; press `p` while running to stop. `./w.sh --pentest` opens the
same modal on startup. On a single card the engine round-robins channel batches
rebuilt from the live AP list, so APs discovered mid-run join automatically.
