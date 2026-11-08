# TASK — portrait UI + 8-digit PIN brute force

GOAL: make wifit3 usable one-handed on a ~50-column phone screen, and add a one-press
"PIN 8" job that tries every 8-digit numeric PSK (00000000–99999999) against a captured
handshake. Not WPS: this is the WPA passphrase keyspace.

## A. 8-digit PIN crack (backend first)
- [x] Measure phone CPU rate (6 threads ≈ 2.4k PMK/s → 10^8 ≈ 11.6 h, resumable)
- [x] `ToolName.PIN_CRACK` + `PinCrackTool` (thread pool, resume offset, pause/stop, ETA)
- [x] Register tool; quick-start button "PIN 8" in vault item (no modal)
- [x] Tests: cracks a known numeric PSK, resumes from offset, stops, exhausts
- [x] Numbers for the GPU/CPU question (hashcat mask on PC)

## B. Portrait cleanup (verify with a 50x22 pty capture each step)
- [x] AP table: essential columns only (done in previous session)
- [x] Scanner filter bar: compact tier below 54 cols hides the silenced box, all controls fit
- [x] Scanner log panel: 5 rows on short screens (-short vertical breakpoint)
- [x] Vault item: 4 cracker buttons in a 2x2 grid, panel rules/selected-count hidden on phones
- [x] Vault drawer: list is an 8-row strip on phones, detail panel gets the rest
- [x] Splash: START/Uninstall row fits; bring-up card no stray glyphs
- [x] Full test suite green (5069 passed)

NOW: done — delivered (PIN 8 tool + portrait pass).
