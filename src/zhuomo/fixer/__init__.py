"""Safe backup, untouched-region zero-diff verification, and auto-fix package."""

from zhuomo.fixer.backup import (
    create_timestamped_backup,
    restore_from_backup,
    verify_untouched_records,
)
from zhuomo.fixer.engine import FixEngine

__all__ = [
    "FixEngine",
    "create_timestamped_backup",
    "restore_from_backup",
    "verify_untouched_records",
]
