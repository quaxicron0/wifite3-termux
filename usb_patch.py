"""Run wifit3 on unrooted Android: the one fd ``termux-usb`` grants becomes its USB backend.

Android denies libusb enumeration and ``libusb_open`` on ``/dev/bus/usb``, so the only usable
device is the one ``termux-usb`` passes as an inherited fd. This wraps that fd with
``libusb_wrap_sys_device`` and registers a backend that serves exactly that device. Import it
before ``wifit3.__main__.main()`` runs; the fd is consumed from the trailing argv.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import re
import sys
from typing import List, Optional

import usb.core
from usb.backend import libusb1

from wifit3.device.backend import UsbBackend, set_usb_backend_factory

logger = logging.getLogger(__name__)

_LIBUSB_OPTION_NO_DEVICE_DISCOVERY = 2
_LIBUSB_ERRORS = {
    -1: "I/O error",
    -2: "invalid parameter",
    -3: "access denied",
    -4: "no such device (unplugged?)",
    -5: "not found",
    -12: "not supported",
}
_USBFS_NODE = re.compile(r"/usb/(\d+)/(\d+)$")
_DEFAULT_LIBUSB = "/data/data/com.termux/files/usr/lib/libusb-1.0.so"

_libusb_ref: Optional[ctypes.CDLL] = None


class TermuxUsbBackend(UsbBackend):
    """wifi3's USB backend over the single device the termux-usb fd exposes."""

    def __init__(self, device: usb.core.Device, node: Optional[str] = None) -> None:
        self._device = device
        self._node = node

    def enumerate(self) -> List[usb.core.Device]:
        return [self._device]

    def find(self, vid: int, pid: int, bus: Optional[int] = None,
             address: Optional[int] = None) -> Optional[usb.core.Device]:
        matches = self._matches(vid, pid)
        if bus is not None and address is not None:
            exact = [d for d in matches if (d.bus, d.address) == (bus, address)]
            if exact:
                return exact[0]
        # termux-usb re-addresses the node between grants, so a stale (bus, address) must not
        # hide the only device we have. VID:PID is the real identity here.
        return matches[0] if matches else None

    def find_all(self, vid: int, pid: int) -> List[usb.core.Device]:
        return self._matches(vid, pid)

    def node_path(self, dev: usb.core.Device) -> Optional[str]:
        return self._node

    def _matches(self, vid: int, pid: int) -> List[usb.core.Device]:
        return [d for d in self.enumerate() if (d.idVendor, d.idProduct) == (vid, pid)]


class _OneHandleLibusb(libusb1._LibUSB):
    """A libusb backend pinned to one already-open handle.

    ``libusb_open`` cannot succeed on unrooted Android and the granted fd is single-use, so
    open/close reuse the wrapped handle instead of touching the device node again.
    """

    def __init__(self, lib: ctypes.CDLL, handle: Optional[ctypes.c_void_p] = None) -> None:
        super().__init__(lib)
        self._handle = handle

    def use_handle(self, handle: ctypes.c_void_p) -> None:
        self._handle = handle

    def open_device(self, dev):
        if self._handle is None:
            raise usb.core.USBError("termux-usb handle is not available")
        return self._handle

    def close_device(self, dev_handle) -> None:
        # libusb_close would consume the only fd Android will ever hand us; the OS reclaims
        # it when the process exits.
        self._handle = dev_handle


class _WrappedDeviceRef:
    """The only part of ``libusb1._Device`` the backend reads: the ``libusb_device *``."""

    def __init__(self, devid: ctypes.c_void_p) -> None:
        self.devid = devid


def _libusb_path() -> str:
    prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
    candidates = (
        os.environ.get("WIFIT3_LIBUSB"),
        f"{prefix}/lib/libusb-1.0.so",
        _DEFAULT_LIBUSB,
        "/usr/lib/libusb-1.0.so",
        ctypes.util.find_library("usb-1.0"),
    )
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    raise RuntimeError("libusb-1.0 not found: run `pkg install libusb` or set WIFIT3_LIBUSB")


def _disable_device_discovery(path: str) -> None:
    """Set the pre-init libusb option: never scan /dev/bus/usb, which Android makes unreadable."""
    global _libusb_ref
    _libusb_ref = ctypes.CDLL(path)
    try:
        set_option = _libusb_ref.libusb_set_option
    except AttributeError:
        logger.warning("libusb has no libusb_set_option; device discovery stays enabled")
        return
    set_option.argtypes = [ctypes.c_void_p, ctypes.c_int]
    set_option.restype = ctypes.c_int
    # ctx must be NULL and this must run before libusb_init: it is a per-library default.
    set_option(None, _LIBUSB_OPTION_NO_DEVICE_DISCOVERY)


def _validate_fd(fd: int) -> None:
    try:
        os.fstat(fd)
    except OSError as exc:
        raise RuntimeError(
            f"fd {fd} is not open: the termux-usb grant was not inherited by this process"
        ) from exc


def _usbfs_location(fd: int) -> tuple[Optional[str], Optional[int], Optional[int]]:
    """The usbfs node, bus and address behind ``fd``, where Android exposes them."""
    # run_wifit3.sh exports the path it picked; the fd symlink is the fallback for manual runs.
    target = os.environ.get("WIFIT3_USB_NODE", "")
    if not target:
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            return None, None, None
    match = _USBFS_NODE.search(target)
    if match is None:
        return target or None, None, None
    return target, int(match.group(1)), int(match.group(2))


def _wrap_fd(backend: _OneHandleLibusb, fd: int) -> ctypes.c_void_p:
    wrap = backend.lib.libusb_wrap_sys_device
    wrap.argtypes = [ctypes.c_void_p, ctypes.c_ssize_t, ctypes.POINTER(ctypes.c_void_p)]
    wrap.restype = ctypes.c_int
    handle = ctypes.c_void_p()
    rc = wrap(backend.ctx, fd, ctypes.byref(handle))
    if rc != 0:
        reason = _LIBUSB_ERRORS.get(rc, "unknown error")
        raise RuntimeError(
            f"libusb_wrap_sys_device(fd={fd}) failed with {rc} ({reason}); "
            "is the termux-usb permission still valid?"
        )
    return handle


def _device_from_handle(backend: _OneHandleLibusb, handle: ctypes.c_void_p,
                        node: Optional[str], bus: Optional[int],
                        address: Optional[int]) -> usb.core.Device:
    get_device = backend.lib.libusb_get_device
    get_device.argtypes = [ctypes.c_void_p]
    get_device.restype = ctypes.c_void_p
    devid = get_device(handle)
    if not devid:
        raise RuntimeError("libusb_get_device returned NULL for the wrapped handle")

    device = usb.core.Device(_WrappedDeviceRef(devid), backend)
    # Wrapped sys devices report no bus/address; recover them so DeviceID carries the real node.
    if not device.bus and bus:
        device.bus = bus
    if not device.address and address:
        device.address = address

    # Bypass _DeviceHandle.__init__, which calls libusb_open on an fd libusb already owns.
    wrapped = libusb1._DeviceHandle.__new__(libusb1._DeviceHandle)
    wrapped.handle = handle
    wrapped.devid = devid
    backend.use_handle(wrapped)
    device._ctx.handle = wrapped
    return device


def install(fd: int, *, bus: Optional[int] = None,
            address: Optional[int] = None) -> usb.core.Device:
    """Wrap ``fd`` and register the backend; returns the device every wifit3 scan will see."""
    _validate_fd(fd)
    node, node_bus, node_address = _usbfs_location(fd)
    path = _libusb_path()
    _disable_device_discovery(path)
    base = libusb1.get_backend(find_library=lambda _: path)
    if base is None:
        raise RuntimeError(f"libusb could not be loaded from {path}")

    backend = _OneHandleLibusb(base.lib)
    handle = _wrap_fd(backend, fd)
    device = _device_from_handle(
        backend, handle, node,
        bus if bus is not None else node_bus,
        address if address is not None else node_address,
    )
    termux_backend = TermuxUsbBackend(device, node)
    set_usb_backend_factory(lambda: termux_backend)
    logger.info("termux USB: %04x:%04x bus %s address %s (fd %d, %s)",
                device.idVendor, device.idProduct, device.bus, device.address,
                fd, node or "node unknown")
    return device


def install_from_argv(argv: Optional[List[str]] = None) -> Optional[usb.core.Device]:
    """Install from the fd termux-usb appended as the last argv, consuming that argument."""
    argv = sys.argv if argv is None else argv
    if len(argv) < 2 or not argv[-1].isdigit():
        return None
    return install(int(argv.pop()))


_DEVICE = install_from_argv()

if __name__ == "__main__" and _DEVICE is None:
    sys.exit("usage: python usb_patch.py <fd>")
