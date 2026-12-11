"""Explicit process exit codes for CLI and AI Agent orchestration."""

from enum import IntEnum


class ExitCode(IntEnum):
    """Exit codes returned by multi-imsi-home-switcher."""

    SUCCESS = 0
    USAGE_ERROR = 2
    IMSI_UNCHANGED = 10
    WRONG_TARGET_PLMN = 11
    SAFETY_BLOCKED = 20
    PROTOCOL_ERROR = 21
    READER_ERROR = 22
    SERVICE_ERROR = 23
    INTERRUPTED = 130
