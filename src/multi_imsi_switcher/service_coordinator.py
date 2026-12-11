"""Optional, safe systemd service coordinator and Linux/WSL2 advisory locking."""

from dataclasses import dataclass
import os
import stat
import subprocess
import sys
import tempfile
import time
from typing import Callable

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platforms (e.g. Windows)
    fcntl = None


class ServiceCoordinationError(RuntimeError):
    """Raised when locking or systemd service coordination fails."""


@dataclass
class ServiceSnapshot:
    vohive2_active: bool
    pcscd_service_active: bool
    pcscd_socket_active: bool


def default_lock_path() -> str:
    """Choose a safe per-privilege-domain lock path on Linux/WSL2.

    Note: root uses /run/lock/..., while non-root users use $XDG_RUNTIME_DIR or a per-UID
    path in tempdir. Lock coordination applies within the same privilege domain (root vs non-root
    invocations do not share one lock file due to fs.protected_regular sticky-dir limits).
    """
    if hasattr(os, "geteuid") and os.geteuid() == 0 and os.path.isdir("/run/lock"):
        return "/run/lock/multi-imsi-home-switcher.lock"
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime and os.path.isdir(xdg_runtime):
        return os.path.join(xdg_runtime, "multi-imsi-home-switcher.lock")
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return os.path.join(tempfile.gettempdir(), f"multi-imsi-home-switcher-{uid}.lock")


class OperationLock:
    """Non-blocking POSIX fcntl advisory file lock protecting smartcard operations.

    Supported on Linux/WSL2 for inspect, dry-run, switch, and --manage-vohive2 within the
    same privilege domain; non-POSIX platforms without fcntl do not enforce advisory locking.
    """

    def __init__(self, lock_path: str | None = None) -> None:
        self.lock_path = lock_path or default_lock_path()
        self._fd: int | None = None

    def acquire(self) -> None:
        if os.path.islink(self.lock_path):
            raise ServiceCoordinationError(f"Refusing symlink lock path: {self.lock_path}")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.lock_path, flags, 0o600)
        except OSError as exc:
            raise ServiceCoordinationError(f"Cannot open lock file {self.lock_path}: {exc}") from exc

        try:
            st = os.fstat(fd)
        except OSError as exc:
            os.close(fd)
            raise ServiceCoordinationError(f"Cannot stat lock file {self.lock_path}: {exc}") from exc

        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            raise ServiceCoordinationError(f"Lock path is not a regular file: {self.lock_path}")
        if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
            os.close(fd)
            raise ServiceCoordinationError(
                f"Lock file {self.lock_path} is owned by uid {st.st_uid}, expected {os.geteuid()}."
            )

        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                os.close(fd)
                raise ServiceCoordinationError(
                    "Another multi-imsi-home-switcher instance holds the operation lock."
                ) from exc
            except OSError as exc:
                os.close(fd)
                raise ServiceCoordinationError(f"Failed to lock {self.lock_path}: {exc}") from exc
        self._fd = fd

    def release(self) -> None:
        if self._fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None


def default_command_runner(cmd: list[str], timeout: float = 10.0) -> tuple[int, str, str]:
    """Run subprocess command with explicit timeout and error classification."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"command_timeout after {timeout}s: {' '.join(cmd)}"
    except FileNotFoundError:
        return 127, "", f"command_not_found: {cmd[0]}"
    except OSError as exc:
        return 126, "", f"os_error: {exc}"


class VoHiveServiceCoordinator:
    """Safely coordinates stopping VoHive2, starting pcscd, and verifying full state restoration.

    - Linux/systemd only; never edits user systemd unit files.
    - Tracks original active state of vohive2.service, pcscd.service, and pcscd.socket.
    - Verifies ALL three units match their original state after restore().
    """

    def __init__(
        self,
        runner: Callable[..., tuple[int, str, str]] = default_command_runner,
        sleep_fn: Callable[[float], None] = time.sleep,
        use_sudo: bool = False,
        command_timeout: float = 10.0,
    ) -> None:
        self._runner = runner
        self._sleep = sleep_fn
        self._use_sudo = use_sudo
        self._command_timeout = command_timeout
        self.snapshot: ServiceSnapshot | None = None
        self.restored: bool | None = None
        self.restore_error: str | None = None

    def _run_cmd(self, cmd: list[str]) -> tuple[int, str, str]:
        try:
            return self._runner(cmd, timeout=self._command_timeout)
        except TypeError:
            # Support test runners that only accept (cmd)
            return self._runner(cmd)

    def _systemctl(self, *args: str) -> tuple[int, str, str]:
        cmd = (["sudo"] if self._use_sudo else []) + ["systemctl", *args]
        return self._run_cmd(cmd)

    def _query_unit_state(self, unit: str) -> tuple[bool | None, str, str | None]:
        rc, out, err = self._run_cmd(["systemctl", "is-active", unit])
        state = out.strip()
        if rc == 124:
            return None, state or "timeout", f"query_timeout({unit}): {err}"
        if rc in (126, 127):
            return None, state or "unavailable", f"query_unavailable({unit}): {err}"
        if state == "active" and rc == 0:
            return True, state, None
        if state == "inactive" and rc == 3:
            return False, state, None
        if state in ("failed", "activating", "deactivating", "reloading", "unknown"):
            return None, state, f"unreliable_unit_state({unit}, rc={rc}, state={state!r}): {err}"
        return None, state or "error", f"query_error({unit}, rc={rc}, state={state!r}): {err}"

    def _query_active(self, unit: str) -> tuple[bool | None, str | None]:
        active, _, err = self._query_unit_state(unit)
        return active, err

    def prepare_for_pcsc(self) -> ServiceSnapshot:
        """Record original unit states, stop vohive2 if active, and ensure pcscd is active."""
        if not sys.platform.startswith("linux"):
            raise ServiceCoordinationError("--manage-vohive2 is only supported on Linux with systemd.")

        v_act, v_err = self._query_active("vohive2.service")
        p_act, p_err = self._query_active("pcscd.service")
        s_act, s_err = self._query_active("pcscd.socket")
        for err, val in ((v_err, v_act), (p_err, p_act), (s_err, s_act)):
            if err is not None:
                raise ServiceCoordinationError(err)
            if val is None:
                raise ServiceCoordinationError("Unable to establish reliable systemd unit snapshot.")

        assert v_act is not None and p_act is not None and s_act is not None
        snap = ServiceSnapshot(
            vohive2_active=v_act,
            pcscd_service_active=p_act,
            pcscd_socket_active=s_act,
        )
        self.snapshot = snap

        if snap.vohive2_active:
            rc, _, err = self._systemctl("stop", "vohive2.service")
            if rc != 0:
                raise ServiceCoordinationError(f"Failed to stop vohive2.service (rc={rc}): {err}")
            self._sleep(1.0)

        if not snap.pcscd_service_active:
            rc, _, err = self._systemctl("start", "pcscd.service")
            if rc != 0:
                raise ServiceCoordinationError(f"Failed to start pcscd.service (rc={rc}): {err}")
            self._sleep(1.0)

        return snap

    def _reconcile_unit(self, unit: str, desired_active: bool, errors: list[str]) -> None:
        cur, raw_state, q_err = self._query_unit_state(unit)
        if cur == desired_active and q_err is None:
            return
        if raw_state in ("activating", "deactivating", "reloading"):
            self._sleep(1.0)
            cur, raw_state, q_err = self._query_unit_state(unit)
            if cur == desired_active and q_err is None:
                return
        if q_err is not None and (q_err.startswith("query_timeout") or q_err.startswith("query_unavailable")):
            errors.append(q_err)
            return
        # Trusted snapshot already exists: attempt one bounded start/stop even if failed/transitional
        action = "start" if desired_active else "stop"
        rc, _, err = self._systemctl(action, unit)
        if rc != 0:
            errors.append(f"{action} {unit} failed (rc={rc}): {err}")

    def restore(self) -> tuple[bool | None, str | None]:
        """Restore original state of vohive2.service, pcscd.service, and pcscd.socket and verify all three."""
        if self.snapshot is None:
            self.restored = None
            self.restore_error = None
            return None, None

        snap = self.snapshot
        errors: list[str] = []

        if snap.vohive2_active:
            if not snap.pcscd_service_active:
                self._reconcile_unit("pcscd.service", False, errors)
                self._sleep(1.0)
            self._reconcile_unit("vohive2.service", True, errors)
            self._sleep(1.0)
            # If vohive2.service Wants=pcscd.service or socket activation started pcscd, stop it once more
            if not snap.pcscd_service_active:
                self._reconcile_unit("pcscd.service", False, errors)
            self._reconcile_unit("pcscd.socket", snap.pcscd_socket_active, errors)
        else:
            self._reconcile_unit("vohive2.service", False, errors)
            self._reconcile_unit("pcscd.service", snap.pcscd_service_active, errors)
            self._reconcile_unit("pcscd.socket", snap.pcscd_socket_active, errors)

        # Final authoritative verification across ALL three units
        final_checks = [
            ("vohive2.service", snap.vohive2_active),
            ("pcscd.service", snap.pcscd_service_active),
            ("pcscd.socket", snap.pcscd_socket_active),
        ]
        for unit, expected in final_checks:
            actual, raw_state, q_err = self._query_unit_state(unit)
            if raw_state in ("activating", "deactivating", "reloading"):
                self._sleep(1.0)
                actual, raw_state, q_err = self._query_unit_state(unit)
            if q_err is not None:
                errors.append(q_err)
            elif actual != expected:
                errors.append(
                    f"state_mismatch({unit}: expected={'active' if expected else 'inactive'}, "
                    f"actual={'active' if actual else 'inactive'})"
                )

        ok = len(errors) == 0
        self.restored = ok
        self.restore_error = "; ".join(errors) if errors else None
        return ok, self.restore_error
