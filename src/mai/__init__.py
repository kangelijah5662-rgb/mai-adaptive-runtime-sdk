"""Local capability execution. Only trusted hosts configure executables."""

from .engine import Intelligence, TaskError
from .local import LocalModel
from .registry import CAPABILITIES

__all__ = ["Intelligence", "TaskError", "CAPABILITIES", "LocalModel"]
