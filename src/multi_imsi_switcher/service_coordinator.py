"""Optional, safe systemd service coordinator for VoHive2 and pcscd/pcscd.socket."""

from dataclasses import dataclass
import fcntl
import os
import subprocess
import time
from typing import Callable


class ServiceCoordinationError(RuntimeError):
    """Raised when systemd service coordination fails."""


@dataclass
class ServiceSnapshot:
    vohive2_active: bool
    pcscd_service_active: bool
    pcscd_socket_active: bool


def default_command_runner(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


class VoHiveServiceCoordinator:
    """Safely coordinates stopping VoHive2, starting pcscd, and restoring original state.

    - Never edits user systemd unit files.
    - Tracks original state of vohive2.service, pcscd.service, and pcscd.socket.
    - Uses an advisory file lock to prevent concurrent reader access.
    - Handles Wants=pcscd.service / pcscd.socket re-triggering on VoHive2 restart.
    """

    def __init__(
        self,
        runner: Callable[[list[str]], tuple[int, str, str]] = default_command_runner,
        sleep_fn: Callable[[float], None] = time.sleep,
        lock_path: str = "/tmp/multi-imsi-home-switcher.lock",
        use_sudo: bool = False,
    ) -> None:
        self._runner = runner
        self._sleep = sleep_fn
        self._lock_path = lock_path
        self._use_sudo = use_sudo
        self._lock_fd: int | None = None
        self.snapshot: ServiceSnapshot | None = None
        self.restored: bool | None = None

    def _systemctl(self, *args: str) -> tuple[int, str, str]:
        cmd = (["sudo"] if self._use_sudo else []) + ["systemctl", *args]
        return self._runner(cmd)

    def _is_active(self, unit: str) -> bool:
        rc, out, _ = self._runner(["systemctl", "is-active", unit])
        return rc == 0 and out.strip() == "active"

    def acquire_lock(self) -> None:
        fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise ServiceCoordinationError("Another multi-imsi-home-switcher instance holds the lock.") from exc
        self._lock_fd = fd

    def release_lock(self) -> None:
        if self._lock_fd is not None:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self._lock_fd)
                self._lock_fd = None

    def prepare_for_pcsc(self) -> ServiceSnapshot:
        """Record current unit states, stop vohive2 if active, and ensure pcscd is active."""
        self.acquire_lock()
        snap = ServiceSnapshot(
            vohive2_active=self._is_active("vohive2.service"),
            pcscd_service_active=self._is_active("pcscd.service"),
            pcscd_socket_active=self._is_active("pcscd.socket"),
        )
        self.snapshot = snap

        if snap.vohive2_active:
            rc, _, err = self._systemctl("stop", "vohive2.service")
            if rc != 0:
                raise ServiceCoordinationError(f"Failed to stop vohive2.service: {err}")
            self._sleep(1.0)

        if not snap.pcscd_service_active:
            rc, _, err = self._systemctl("start", "pcscd.service")
            if rc != 0:
                raise ServiceCoordinationError(f"Failed to start pcscd.service: {err}")
            self._sleep(1.0)

        return snap

    def restore(self) -> bool:
        """Restore original vohive2 / pcscd state cleanly; returns True if verified."""
        if self.snapshot is None:
            self.release_lock()
            return True

        snap = self.snapshot
        ok = True
        try:
            if snap.vohive2_active:
                if not snap.pcscd_service_active:
                    rc, _, _ = self._systemctl("stop", "pcscd.service")
                    if rc != 0:
                        ok = False
                    self._sleep(1.0)

                rc, _, _ = self._systemctl("start", "vohive2.service")
                if rc != 0:
                    ok = False
                self._sleep(1.0)

                # If vohive2.service has Wants=pcscd.service or socket activation triggered pcscd,
                # stop pcscd.service once more so VoHive2 can claim USB usbfs exclusively.
                if not snap.pcscd_service_active and self._is_active("pcscd.service"):
                    rc, _, _ = self._systemctl("stop", "pcscd.service")
                    if rc != 0:
                        ok = False

                if not self._is_active("vohive2.service"):
                    ok = False
            else:
                if not snap.pcscd_service_active and self._is_active("pcscd.service"):
                    rc, _, _ = self._systemctl("stop", "pcscd.service")
                    if rc != 0:
                        ok = False
                if not snap.pcscd_socket_active and self._is_active("pcscd.socket"):
                    rc, _, _ = self._systemctl("stop", "pcscd.socket")
                    if rc != 0:
                        ok = False
        finally:
            self.release_lock()

        self.restored = ok
        return ok
