"""A filtered-out AP is still evicted when it expires."""
from contextlib import asynccontextmanager
import time

import pytest
from textual.app import App
from textual.widgets import Button, Input, Label, Select

from wifit3.models import AccessPoint
from wifit3.ui.ap_table import APTable
from wifit3.wlan.sink import WlanSink
from wifit3.persist.vault import Vault
from wifit3.ui.app import WifiteApp
from wifit3.ui.screens.filter import EncryptionFilter, FilterBar, ScanFilter
from wifit3.ui.screens.scanner import ScannerView


class _FakeIface:
    def __init__(self, supported):
        self.supported_channels = supported
        self.current_channel = supported[0] if supported else 1
        self.chipset = "test"
        self._is_hopping = True
        self.stop_calls = 0
        self.start_calls = 0

    async def stop_hopping(self):
        self.stop_calls += 1
        self._is_hopping = False

    async def start_hopping(self, channels=None, interval=0.25):
        self.start_calls += 1
        self._is_hopping = True


class _FakeArray:
    def __init__(self, aps, supported):
        self.access_points = {ap.bssid: ap for ap in aps}
        self._sink = WlanSink()
        self._sink.access_points = self.access_points
        self.clients = {}
        self.forged_macs = set()
        self.supported_channels = supported
        self.members = [_FakeIface(supported)] if supported else []
        self.stop_calls = 0
        self.start_calls = 0

    def guessid(self, ap):
        return self._sink.guessid(ap)

    def get_access_points(self, include_eviltwin=True):
        return list(self.access_points.values())

    def remove_access_point(self, bssid):
        return self.access_points.pop(bssid, None)

    def select_iface(self, channel):
        return next((iface for iface in self.members if channel in iface.supported_channels), None)

    async def start_hopping(self, channels=None, interval=0.25, include_dfs_channels=True):
        self.start_calls += 1

    async def stop_hopping(self):
        self.stop_calls += 1

    @asynccontextmanager
    async def claim(self, iface):
        await iface.stop_hopping()
        try:
            yield iface
        finally:
            await iface.start_hopping()


class _ScannerHost(App):
    CSS = WifiteApp.CSS
    guessid = WifiteApp.guessid

    def __init__(self, array):
        super().__init__()
        self.array = array
        self.pbc_enabled = True
        self.target_ap = None
        self.vault = Vault()
        self.persist_calls = 0

    def persist_config(self) -> None:
        self.persist_calls += 1

    def on_mount(self) -> None:
        self.push_screen(ScannerView())


@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "encryption_label_text", "channels_label_text", "power_label_id"), [
    (75, None, None, None), (76, None, "Ch", None), (83, None, "Ch", None),
    (84, "Enc", "Ch", "#filter-power-short-label"), (88, "Enc", "Ch", "#filter-power-short-label"),
    (89, "Enc", "Channel", "#filter-power-short-label"),
    (97, "Enc", "Channel", "#filter-power-short-label"),
    (98, "Encryption", "Channel", "#filter-power-label"),
])
async def test_filter_bar_labels_shrink_then_hide_as_the_terminal_narrows(
        width, encryption_label_text, channels_label_text, power_label_id):
    app = _ScannerHost(_FakeArray([], list(range(1, 15)) + [36, 40, 149]))
    async with app.run_test(size=(width, 24)) as pilot:
        await pilot.pause(0)
        scanner = app.screen
        encryption_label = scanner.query_one("#filter-encryption-label", Label)
        channels_label = scanner.query_one("#filter-channels-label", Label)
        encryption = scanner.query_one("#filter-encryption")
        filter_input = scanner.query_one("#filter-text", Input)
        assert str(scanner.query_one("#filter-channels", Button).label) == "2.4G + 5G"

        assert filter_input.region.y == encryption.region.y
        for label, text in ((encryption_label, encryption_label_text),
                            (channels_label, channels_label_text)):
            if text is None:
                assert label.display is False
            else:
                assert label.region.height == 1
                assert label.region.width == len(text)
        for label_id in ("#filter-power-label", "#filter-power-short-label"):
            assert scanner.query_one(label_id, Label).display is (label_id == power_label_id)
        if channels_label_text is not None:
            assert scanner.query_one(FilterBar).max_scroll_x == 0


@pytest.mark.asyncio
async def test_filter_bar_scrolls_when_future_controls_exceed_its_width():
    app = _ScannerHost(_FakeArray([], [1, 6, 11]))
    async with app.run_test(size=(54, 24)) as pilot:
        await pilot.pause(0)
        filter_bar = app.screen.query_one(FilterBar)
        filter_input = filter_bar.query_one("#filter-text", Input)
        assert 16 <= filter_input.region.width <= 32
        assert filter_bar.max_scroll_x > 0


@pytest.mark.asyncio
async def test_phone_width_fits_the_filter_bar_without_horizontal_scrolling():
    app = _ScannerHost(_FakeArray([], [1, 6, 11]))
    async with app.run_test(size=(50, 24)) as pilot:
        await pilot.pause(0)
        scanner = app.screen
        filter_bar = scanner.query_one(FilterBar)
        assert filter_bar.max_scroll_x == 0
        assert scanner.query_one("#filter-hide-silenced").display is False
        assert scanner.query_one("#filter-text", Input).region.width >= 8


@pytest.mark.asyncio
async def test_capital_p_opens_the_power_dropdown():
    app = _ScannerHost(_FakeArray([], [1, 6, 11]))
    async with app.run_test(size=(120, 24)) as pilot:
        await pilot.pause(0)
        await pilot.press("P")
        await pilot.pause(0)
        power = app.screen.query_one("#filter-power", Select)
        assert power.has_focus_within and power.expanded


@pytest.mark.asyncio
async def test_p_opens_pentest_authorization_modal(mocker):
    from wifit3.ui.screens.scanner import PentestConfirmModal
    app = _ScannerHost(_FakeArray([], [1, 6, 11]))
    run = mocker.patch("wifit3.ui.screens.scanner.PentestMassCampaign.run", return_value=True)
    async with app.run_test(size=(50, 24)) as pilot:
        await pilot.pause(0)
        await pilot.press("p")
        await pilot.pause(0)
        assert isinstance(app.screen, PentestConfirmModal)
        assert run.call_count == 0
        await pilot.press("escape")
        await pilot.pause(0)
        assert app.screen._pentest is None
        # Clicking START must resolve Button.Pressed annotations and start the campaign.
        await pilot.press("p")
        await pilot.pause(0)
        await pilot.click("#start")
        await pilot.pause(0)
        assert run.call_count == 1
        assert app.screen._pentest is not None


@pytest.mark.asyncio
async def test_power_filter_hides_rows_but_keeps_registry():
    near_ap = AccessPoint(bssid="aa:bb:cc:00:00:01", ssid="Near", channel=1,
                          signal_by_card={"card": -50})
    far_ap = AccessPoint(bssid="aa:bb:cc:00:00:02", ssid="Far", channel=1,
                         signal_by_card={"card": -85})

    app = _ScannerHost(_FakeArray([near_ap, far_ap], [1, 6, 11]))
    async with app.run_test() as pilot:
        await pilot.pause(0)
        scanner = app.screen
        table = scanner.query_one("#ap-table", APTable)

        scanner._scan_filter = ScanFilter(min_signal=-80)
        scanner.refresh_table()
        assert table.row_count == 1
        assert near_ap.bssid in scanner.ap_cache
        assert far_ap.bssid in app.array.access_points


@pytest.mark.asyncio
async def test_encryption_filter_hides_rows_but_keeps_registry():
    open_ap = AccessPoint(bssid="aa:bb:cc:00:00:01", ssid="OpenNet", channel=1, encryption="OPEN")
    wpa2_ap = AccessPoint(bssid="aa:bb:cc:00:00:02", ssid="SecureNet", channel=1, akms=["PSK"])

    app = _ScannerHost(_FakeArray([open_ap, wpa2_ap], [1, 6, 11]))
    async with app.run_test() as pilot:
        await pilot.pause(0)
        scanner = app.screen
        assert isinstance(scanner, ScannerView)
        table = scanner.query_one("#ap-table", APTable)

        scanner.refresh_table()
        assert table.row_count == 2

        scanner._scan_filter = ScanFilter(encryption=EncryptionFilter.WPA)
        scanner.refresh_table()
        assert table.row_count == 1
        assert wpa2_ap.bssid in scanner.ap_cache
        assert open_ap.bssid not in scanner.ap_cache
        # Display-only: the hidden AP is still in the registry.
        assert open_ap.bssid in app.array.access_points

        scanner._scan_filter = ScanFilter()
        scanner.refresh_table()
        assert table.row_count == 2
        assert open_ap.bssid in scanner.ap_cache


@pytest.mark.asyncio
async def test_filtered_ap_is_evicted_after_it_expires():
    open_ap = AccessPoint(bssid="aa:bb:cc:00:00:01", ssid="OpenNet", channel=1, encryption="OPEN")
    app = _ScannerHost(_FakeArray([open_ap], [1, 6, 11]))

    async with app.run_test() as pilot:
        await pilot.pause(0)
        scanner = app.screen
        scanner._scan_filter = ScanFilter(encryption=EncryptionFilter.WPA)
        open_ap.last_seen = time.time() - 31

        scanner.refresh_table()

        assert open_ap.bssid not in app.array.access_points
        assert open_ap.bssid not in scanner.ap_cache




@pytest.mark.asyncio
async def test_status_indicators_show_radio_and_capture_counts():
    from wifit3.ui.screens.scanner import _StatusIndicators
    app = _ScannerHost(_FakeArray([], [1, 6, 11]))
    async with app.run_test(size=(50, 24)) as pilot:
        await pilot.pause(0)
        app.screen._update_status_indicators()
        text = str(app.screen.query_one(_StatusIndicators).render())
        assert "CH:" in text and "AP:" in text and "CAP:" in text


@pytest.mark.asyncio
async def test_pentest_bar_and_autostart_cracking(mocker):
    from wifit3.ui.screens.scanner import PentestConfirmModal
    from wifit3.campaigns.pentest import PentestStats

    app = _ScannerHost(_FakeArray([], [1, 6, 11]))
    app.active_jobs = []
    mocker.patch.object(app.vault, "all_captures", return_value=[object()])
    async with app.run_test(size=(62, 37)) as pilot:
        await pilot.pause(0)
        scanner = app.screen
        run = mocker.patch("wifit3.ui.screens.scanner.PentestMassCampaign.run",
                           side_effect=lambda *_a, **_kw: (setattr(scanner._pentest, "stats", PentestStats(total=27)), True)[1])
        autocrack = mocker.patch.object(scanner, "action_crack_all")
        await pilot.press("p")
        await pilot.pause(0)
        assert isinstance(app.screen, PentestConfirmModal)
        await pilot.click("#start")
        await pilot.pause(0)
        assert run.call_count == 1
        assert autocrack.call_count == 1
        # Status bar must not crash on a live campaign.
        scanner._update_pentest_bar()
