import json
import threading
import time
from pathlib import Path

import pytest

from wifit3.crack import wpa_psk
from wifit3.crack.hc22000_format import parse_hc22000
from wifit3.dot11 import wpa
from wifit3.models import PersistedCapture, ToolStatus
from wifit3.models.access_point import CaptureType
from wifit3.models.jobs import JobAction, JobState, ToolName
from wifit3.ui.vault.tools_ui import UI_TOOLS
from wifit3.vault.tools.pin_crack import PinCrackTool, pin_state_path

_ESSID = "pin-test"
_BSSID = "fc690c158264"
_CLIENT = "aabbccddeeff"
_JOIN_SECONDS = 10.0


def _pmkid_line(psk: str) -> str:
    """A ``WPA*01`` line whose PMKID is ``psk``'s for ``_ESSID``."""
    pmk = wpa.derive_pmk(psk, _ESSID.encode())
    pmkid = wpa_psk.pmkid(pmk, bytes.fromhex(_BSSID), bytes.fromhex(_CLIENT))
    return f"WPA*01*{pmkid.hex()}*{_BSSID}*{_CLIENT}*{_ESSID.encode().hex()}***"


def _job(tmp_path: Path, hashlines: list[str], digits: int | None = None,
         job_id: str = "job") -> tuple[JobState, str]:
    capture_path = tmp_path / f"{job_id}.hc22000"
    capture_path.write_text("".join(f"{line}\n" for line in hashlines), encoding="utf-8")
    config = {} if digits is None else {"digits": digits}
    job = JobState(job_id=job_id, tool_name="pin_crack", capture_path=str(capture_path),
                   hashlines_path=str(capture_path), status=ToolStatus.RUNNING,
                   progress_msg="", config=config)
    return job, str(capture_path)


def _launch(tool: PinCrackTool, job: JobState, capture_path: str) -> None:
    tool.launch(job, PersistedCapture(type=CaptureType.PMKID, timestamp=0, path=capture_path,
                                      bssid="fc:69:0c:15:82:64"))


def _join(tool: PinCrackTool, job: JobState) -> None:
    for thread in tool._runs[job.job_id].threads:
        thread.join(timeout=_JOIN_SECONDS)
        assert not thread.is_alive()


def _gate_pmk(mocker) -> tuple[threading.Event, threading.Event, list[str]]:
    """Patch ``wpa.derive_pmk`` so workers block inside their first PMK until released;
    the candidates they picked accumulate in the returned list."""
    entered, release = threading.Event(), threading.Event()
    seen: list[str] = []
    real_pmk = wpa.derive_pmk

    def gated(psk: str, ssid: bytes) -> bytes:
        seen.append(psk)
        entered.set()
        release.wait(_JOIN_SECONDS)
        return real_pmk(psk, ssid)

    mocker.patch("wifit3.dot11.wpa.derive_pmk", side_effect=gated)
    return entered, release, seen


@pytest.fixture
def tool() -> PinCrackTool:
    return PinCrackTool()


def test_pin_crack_can_crack_any_hashlines_but_not_none(tool):
    assert tool.can_crack([parse_hc22000(_pmkid_line("042"))])
    assert not tool.can_crack([])


def test_pin_crack_finds_the_numeric_pin(tool, tmp_path):
    job, capture_path = _job(tmp_path, [_pmkid_line("042")], digits=3)
    _launch(tool, job, capture_path)
    _join(tool, job)
    result = tool.poll_status(job)
    assert result.status is ToolStatus.SUCCESS
    assert result.keys == ("042",)
    assert result.percent == 100.0


def test_pin_crack_reports_not_found_once_every_pin_is_tried(tool, tmp_path):
    job, capture_path = _job(tmp_path, [_pmkid_line("9999")], digits=2)
    _launch(tool, job, capture_path)
    _join(tool, job)
    result = tool.poll_status(job)
    assert result.status is ToolStatus.FAILURE
    assert "Exhausted 100 PINs" in result.value


def test_pin_crack_launch_rejects_a_capture_without_hashlines(tool, tmp_path):
    empty = tmp_path / "empty.hc22000"
    empty.write_text("", encoding="utf-8")
    job = JobState(job_id="job", tool_name="pin_crack", capture_path=str(empty),
                   hashlines_path=str(empty), status=ToolStatus.RUNNING, progress_msg="")
    with pytest.raises(ValueError):
        _launch(tool, job, str(empty))


def test_pin_crack_defaults_to_the_eight_digit_keyspace(tool, tmp_path):
    job, capture_path = _job(tmp_path, [_pmkid_line("00000042")])
    _launch(tool, job, capture_path)
    run = tool._runs[job.job_id]
    try:
        assert run.total == 100_000_000
    finally:
        tool.apply(JobAction.STOP, job)
        _join(tool, job)


def test_pin_crack_resumes_from_the_checkpoint(tool, tmp_path, mocker):
    job, capture_path = _job(tmp_path, [_pmkid_line("042")], digits=3)
    pin_state_path(capture_path).write_text(json.dumps({"digits": 3, "total": 1000, "offset": 41}))
    _, release, seen = _gate_pmk(mocker)
    _launch(tool, job, capture_path)
    deadline = time.monotonic() + _JOIN_SECONDS
    while "041" not in seen and time.monotonic() < deadline:
        time.sleep(0.01)
    release.set()
    assert "041" in seen                      # the first candidate tried is the checkpoint's
    _join(tool, job)
    assert tool.poll_status(job).keys == ("042",)
    assert not pin_state_path(capture_path).exists()   # a finished keyspace leaves nothing to resume


def test_pin_crack_stop_keeps_a_checkpoint(tool, tmp_path, mocker):
    job, capture_path = _job(tmp_path, [_pmkid_line("zz-never")], digits=3)
    entered, release, _ = _gate_pmk(mocker)
    _launch(tool, job, capture_path)
    assert entered.wait(_JOIN_SECONDS)
    assert tool.apply(JobAction.STOP, job)
    release.set()
    _join(tool, job)
    assert tool.poll_status(job).status is ToolStatus.STOPPED
    state = json.loads(pin_state_path(capture_path).read_text())
    assert 0 < state["offset"] < 1000


def test_pin_crack_pause_holds_the_workers_until_resumed(tool, tmp_path, mocker):
    job, capture_path = _job(tmp_path, [_pmkid_line("042")], digits=3)
    entered, release, _ = _gate_pmk(mocker)
    _launch(tool, job, capture_path)
    assert entered.wait(_JOIN_SECONDS)
    assert tool.apply(JobAction.PAUSE, job)
    release.set()
    time.sleep(0.3)                     # the in-flight picks drain, then the workers park
    run = tool._runs[job.job_id]
    tried = run.tried
    time.sleep(0.2)
    assert run.tried == tried
    result = tool.poll_status(job)
    assert result.status is ToolStatus.RUNNING
    assert JobAction.RESUME in result.actions
    assert tool.apply(JobAction.RESUME, job)
    _join(tool, job)
    assert tool.poll_status(job).keys == ("042",)


def test_the_pin_button_needs_no_launch_modal(tool):
    assert tool.quick_start
    assert ToolName.PIN_CRACK not in UI_TOOLS


def test_pin_crack_tool_exposes_capture_types_for_vault_ui():
    from wifit3.models import HASHLINE_CAPTURE_TYPES
    assert PinCrackTool.capture_types == HASHLINE_CAPTURE_TYPES
