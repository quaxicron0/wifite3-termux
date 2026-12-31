"""Termux:API USB auto-reconnect monitor."""
import pytest

import usb_watch


def test_monitor_detects_disconnect_and_reconnects(mocker):
    node = "/dev/bus/usb/001/004"
    mocker.patch.object(usb_watch, "termux_available", return_value=True)
    mocker.patch.object(usb_watch, "list_nodes", side_effect=[[node], [], [node], [node]])
    grant = mocker.patch.object(usb_watch, "grant_fd", return_value=42)
    install = mocker.patch("usb_patch.install")

    app = mocker.MagicMock()
    app._device_timer = mocker.MagicMock()
    app._device_timer._task = "alive"
    app._device_timer._active.is_set.return_value = True
    monitor = usb_watch.TermuxUsbMonitor(app)
    monitor.node = node

    monitor.poll()   # still connected
    assert grant.call_count == 0
    monitor.poll()   # unplugged
    assert monitor.node is None
    assert install.call_count == 0
    monitor.poll()   # replugged -> re-grant + reinstall backend
    assert grant.call_args.args == (node,)
    assert monitor.node == node
    assert install.call_count == 1
    assert install.call_args.args == (42,)
    assert install.call_args.kwargs == {"bus": 1, "address": 4}
    assert monitor.reconnects == 1
    monitor.poll()   # stable, no extra grants
    assert grant.call_count == 1
