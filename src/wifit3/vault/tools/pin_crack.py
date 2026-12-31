"""PinCrackTool: every numeric PIN of a fixed length, tried against a capture.

The 8-digit case (00000000-99999999) is the phone-router keyspace. Threads pull from one
counter, the offset checkpoints to ``<capture>.pin8`` so a stopped run resumes where it
left off, and a hit ends the run once every hashline on that ESSID is cracked.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from wifit3.crack import wpa_psk
from wifit3.crack.hc22000_format import Hc22000Line
from wifit3.dot11 import wpa
from wifit3.models import HASHLINE_CAPTURE_TYPES, PersistedCapture, ToolCapability, ToolResult, ToolStatus
from wifit3.models.jobs import JobAction, JobState, ToolName
from wifit3.persist.config import Config
from wifit3.vault.tools.base import require_hashlines, VaultTool

logger = logging.getLogger(__name__)

PIN_DIGITS = 8
MAX_PIN_DIGITS = 10
_WORKERS = max(1, min(os.cpu_count() or 1, 16))  # all cores: 4 LITTLE + 4 big + 1 prime
_SAVE_EVERY = 4096          # candidates between offset checkpoints
_STATE_SUFFIX = ".pin8"


def pin_state_path(capture_path: str) -> Path:
    return Path(Config.captures_dir) / f"{Path(capture_path).stem}{_STATE_SUFFIX}"


def _format_eta(seconds: Optional[float]) -> str:
    if not seconds or seconds < 0:
        return "?"
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds / 60)}m"
    return f"{seconds / 3600:.1f}h"


@dataclass
class _PinRun:
    digits: int
    total: int
    lines_by_essid: dict[bytes, list[Hc22000Line]]
    state_path: Path
    next_index: int = 0
    tried: int = 0
    keys: list[str] = field(default_factory=list)
    error: Optional[str] = None
    stop: threading.Event = field(default_factory=threading.Event)
    unpaused: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    threads: list[threading.Thread] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)

    @property
    def alive(self) -> bool:
        return any(thread.is_alive() for thread in self.threads)

    @property
    def paused(self) -> bool:
        return not self.unpaused.is_set()

    @property
    def finished(self) -> bool:
        return min(self.next_index, self.total) >= self.total

    @property
    def rate(self) -> float:
        return self.tried / max(time.monotonic() - self.started, 1e-6)

    @property
    def percent(self) -> float:
        return min(100.0, self.tried / self.total * 100.0) if self.total else 100.0


class PinCrackTool(VaultTool):
    name = ToolName.PIN_CRACK
    label = "PIN 8"
    description = "8-digit numeric PIN (00000000-99999999)"
    quick_start = True          # no launch modal: one press queues the job
    capabilities = ToolCapability.KILLABLE | ToolCapability.SINGLETON
    capture_types = HASHLINE_CAPTURE_TYPES

    def __init__(self) -> None:
        self._runs: dict[str, _PinRun] = {}

    def can_crack(self, lines: Sequence[Hc22000Line]) -> bool:
        return bool(lines)

    def launch(self, job: JobState, capture: PersistedCapture) -> None:
        lines = require_hashlines(job.hashlines_path)
        digits = int(job.config.get("digits", PIN_DIGITS))
        if not 1 <= digits <= MAX_PIN_DIGITS:
            raise ValueError(f"PIN length must be 1..{MAX_PIN_DIGITS} digits")
        lines_by_essid: dict[bytes, list[Hc22000Line]] = {}
        for _, line in lines:
            lines_by_essid.setdefault(bytes.fromhex(line.essid), []).append(line)
        # Check PMKID (WPA*01, one HMAC-SHA1) before full 4-way MIC derivations.
        for essid in lines_by_essid:
            lines_by_essid[essid].sort(key=lambda line: 0 if line.kind == "01" else 1)
        state_path = pin_state_path(job.capture_path)
        resume_at = self._resume_offset(state_path, digits)
        run = _PinRun(digits=digits, total=10 ** digits, lines_by_essid=lines_by_essid,
                      state_path=state_path, next_index=resume_at)
        if resume_at:
            logger.info("pin_crack resuming at %s/%s", resume_at, run.total)
        run.unpaused.set()
        self._runs[job.job_id] = run
        for number in range(min(_WORKERS, max(1, run.total))):
            run.threads.append(threading.Thread(
                target=self._worker, args=(run,), daemon=True, name=f"pin8-{number}"))
        for thread in run.threads:
            thread.start()
        logger.info("pin_crack running: %d digits, %d workers", digits, len(run.threads))
        logger.info("pin_crack GPU equivalent on a PC: hashcat -m 22000 -a 3 %s %s",
                    job.hashlines_path, " ".join(["?d"] * digits))

    def poll_status(self, job: JobState, assume_dead: bool = False) -> ToolResult:
        run = self._runs.get(job.job_id)
        if run is not None and not assume_dead and run.alive:
            job.tool_state["offset"] = min(run.next_index, run.total)
            actions = JobAction.STOP | (JobAction.RESUME if run.paused else JobAction.PAUSE)
            return ToolResult(status=ToolStatus.RUNNING, value=self._progress_line(run),
                              percent=run.percent, detail=f"{run.digits}-digit PIN",
                              actions=actions)
        self._runs.pop(job.job_id, None)
        if run is None:
            return ToolResult(status=ToolStatus.STOPPED, value="PIN job is not running",
                              percent=0.0)
        keys = tuple(dict.fromkeys(run.keys))
        if run.error:
            return ToolResult(status=ToolStatus.ERROR, value=run.error, keys=keys)
        if keys:
            self._forget_state(run)
            return ToolResult(status=ToolStatus.SUCCESS,
                              value=f"Cracked! Keys: {', '.join(keys)}",
                              percent=100.0, keys=keys)
        if run.finished:
            self._forget_state(run)
            return ToolResult(status=ToolStatus.FAILURE,
                              value=f"Exhausted {run.total:,} PINs (all {run.digits} digits)",
                              percent=100.0)
        self._checkpoint(run)
        return ToolResult(status=ToolStatus.STOPPED,
                          value=f"Stopped after {run.tried:,} PINs", percent=run.percent)

    def apply(self, action: JobAction, job: JobState) -> bool:
        run = self._live_run(job)
        if run is None:
            return False
        if action is JobAction.PAUSE:
            run.unpaused.clear()
            return True
        if action is JobAction.RESUME:
            run.unpaused.set()
            return True
        if action is JobAction.STOP:
            run.stop.set()
            run.unpaused.set()
            return True
        return False

    # ---- internals ----------------------------------------------------------

    def _worker(self, run: _PinRun) -> None:
        while not run.stop.is_set():
            if not run.unpaused.is_set():
                run.unpaused.wait(0.25)
                continue
            with run.lock:
                index = run.next_index
                if index >= run.total:
                    return
                run.next_index = index + 1
                run.tried += 1
                save = run.tried % _SAVE_EVERY == 0
                if save:
                    self._save_state(run)
            # hashlib.pbkdf2_hmac releases the GIL, so one worker per core runs in
            # parallel; dynamic single-index claiming lets the faster big/prime
            # cores pull proportionally more work instead of waiting on LITTLE cores.
            try:
                self._try_psk(run, f"{index:0{run.digits}d}")
            except Exception as exc:
                logger.exception("pin_crack worker failed")
                run.error = str(exc)
                run.stop.set()
                return

    @staticmethod
    def _try_psk(run: _PinRun, psk: str) -> None:
        with run.lock:
            targets = list(run.lines_by_essid.items())
        for essid, lines in targets:
            pmk = wpa.derive_pmk(psk, essid)
            if not any(wpa_psk.pmk_matches(pmk, line) for line in lines):
                continue
            with run.lock:
                pending = run.lines_by_essid.get(essid)
                if pending is None:
                    return                          # another worker cracked this ESSID
                left = [line for line in pending if not wpa_psk.pmk_matches(pmk, line)]
                if psk not in run.keys:
                    run.keys.append(psk)
                if left:
                    run.lines_by_essid[essid] = left
                else:
                    del run.lines_by_essid[essid]
                if not run.lines_by_essid:
                    run.stop.set()
                return

    @staticmethod
    def _progress_line(run: _PinRun) -> str:
        """Short enough for a phone's one-line job row: the bar carries the percentage."""
        rate = run.rate
        remaining = max(run.total - run.next_index, 0)
        eta = _format_eta(remaining / rate) if rate else "?"
        state = "Paused" if run.paused else "PIN"
        return f"{state} {run.tried:,} · ETA {eta}"

    @staticmethod
    def _save_state(run: _PinRun) -> None:
        """Write the checkpoint. Caller holds ``run.lock``."""
        try:
            run.state_path.parent.mkdir(parents=True, exist_ok=True)
            run.state_path.write_text(json.dumps({"digits": run.digits, "total": run.total,
                                                  "offset": min(run.next_index, run.total),
                                                  "tried": run.tried}))
        except OSError as exc:
            logger.warning("pin_crack state save failed: %s", exc)

    @staticmethod
    def _resume_offset(path: Path, digits: int) -> int:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            return 0
        if data.get("digits") != digits:
            return 0
        return max(0, min(int(data.get("offset", 0)), 10 ** digits))

    def _checkpoint(self, run: _PinRun) -> None:
        with run.lock:
            self._save_state(run)

    @staticmethod
    def _forget_state(run: _PinRun) -> None:
        try:
            run.state_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _live_run(self, job: JobState) -> Optional[_PinRun]:
        run = self._runs.get(job.job_id)
        return run if run is not None and run.alive else None
