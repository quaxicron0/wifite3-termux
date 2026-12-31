#!/usr/bin/env python3
"""Automatic USB adapter disconnect/reconnect recovery on Termux.

On unrooted Android libusb cannot enumerate /dev/bus/usb; Termux:API's `termux-usb`
grants a single file descriptor per permission dialog. When the adapter unplugs,
that fd dies and Android revokes the grant; replugging requires a new `termux-usb -r`.

TermuxUsbMonitor polls `termux-usb -l` alongside the app's device timer and, on
reconnect, re-requests the grant via a short-lived helper that holds the fd open,
dups that fd into this process, and reinstalls usb_patch's backend - no restart.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_NODE_RE = re.compile(r"/dev/bus/usb/\d+/\d+")
_HELPER = str(Path(__file__).resolve().parent / "usb_grant_holder.sh")


def termux_available() -> bool:
    return shutil.which("termux-usb") is not None


def list_nodes() -> list[str]:
    """Current USB device nodes from Termux:API."""
    try:
        out = subprocess.check_output(["termux-usb", "-l"], timeout=4,
                                      stderr=subprocess.DEVNULL, text=True)
    except (OSError, subprocess.SubprocessError):
        return []
    return _NODE_RE.findall(out)


def bus_address(node: str) -> tuple[Optional[int], Optional[int]]:
    m = re.search(r"/usb/(\d+)/(\d+)$", node)
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def _find_helper_fd(pid: int, node: str) -> Optional[int]:
    """Find the inherited fd in the helper process pointing at ``node``."""
    fddir = Path(f"/proc/{pid}/fd")
    try:
        entries = list(fddir.iterdir())
    except OSError:
        return None
    for entry in entries:
        try:
            target = os.readlink(entry)
        except OSError:
            continue
        if target == node or target.startswith(node + " "):
            try:
                dup = os.dup(int(entry.name))
                os.set_inheritable(dup, False)
                return dup
            except OSError:
                continue
    return None


def grant_fd(node: str, timeout: float = 8.0) -> Optional[int]:
    """Ask Termux:API for ``node`` and return a duplicated granted fd for this process."""
    if not Path(_HELPER).is_file():
        return None
    try:
        proc = subprocess.Popen(["termux-usb", "-r", "-e", _HELPER, node],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        logger.warning("termux-usb -r failed: %s", exc)
        return None
    deadline = time.monotonic() + timeout
    fd = None
    while time.monotonic() < deadline:
        fd = _find_helper_fd(proc.pid, node)
        if fd is not None:
            break
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    # The dup keeps the open file description alive; stop the helper.
    try:
        proc.terminate()
        proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass
    return fd


class TermuxUsbMonitor:
    """Polls Termux:API and transparently re-grants the USB fd after a replug."""

    def __init__(self, app) -> None:
        self.app = app
        self.node: Optional[str] = os.environ.get("WIFIT3_USB_NODE") or None
        self._last_nodes: list[str] = []
        self.reconnects = 0

    def poll(self) -> None:
        if not termux_available():
            return
        nodes = list_nodes()
        if nodes == self._last_nodes and self.node is not None:
            return
        self._last_nodes = nodes
        if self.node and self.node not in nodes:
            logger.info("termux USB: adapter %s disconnected", self.node)
            self.node = None
            self._apply(None)
            self._notify("USB adapter disconnected - waiting for reconnect", "warning")
            return
        if self.node is None and nodes:
            # Prefer the previously used node if it came back; otherwise the first device.
            candidate = nodes[0]
            fd = grant_fd(candidate)
            if fd is None:
                logger.info("termux USB: grant pending for %s", candidate)
                return
            try:
                import usb_patch
                bus, address = bus_address(candidate)
                os.environ["WIFIT3_USB_NODE"] = candidate
                usb_patch.install(fd, bus=bus, address=address)
                self.node = candidate
                self.reconnects += 1
                logger.info("termux USB: reconnected %s (fd %d)", candidate, fd)
                self._apply(candidate)
                self._notify(f"USB adapter reconnected ({Path(candidate).name})", "info")
            except Exception as exc:
                os.close(fd)
                logger.warning("termux USB: reinstall failed: %s", exc)
                self._notify(f"USB reconnect failed: {exc}", "error")

    def _apply(self, node: Optional[str]) -> None:
        """Cleanly latch/unlatch the app's fatal-device state so DeviceWatch resumes."""
        watch = getattr(self.app, "device_watch", None)
        if node is None:
            if watch is not None:
                watch._stopped = True
                watch._seen = []
        else:
            if watch is not None:
                watch._stopped = False
                watch._seen = []
            # Re-arm the 0.5s device watch timer if it was stopped on a fatal error.
            timer = getattr(self.app, "_device_timer", None)
            if timer is None or getattr(timer, "_task", None) is None:
                self.app._device_timer = self.app.set_interval(0.5, self.app._poll_devices)
            elif not timer._active.is_set():
                timer.resume()
            # Pop any adapter-lost modal so the app returns to the live screens.
            from wifit3.ui.screens.error_modals import RecoverableErrorModal
            if isinstance(getattr(self.app, "screen", None), RecoverableErrorModal):
                self.app.pop_screen()

    def _notify(self, message: str, severity: str) -> None:
        try:
            self.app.notify(message, title="Termux USB", severity=severity)
        except Exception:
            pass
