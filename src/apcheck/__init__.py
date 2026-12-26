"""Agent Plugin Check. The public API never launches subprocesses implicitly."""

from .core import Target, assess
from .reports import write_reports
from .version import VERSION as __version__

__all__ = ["Target", "__version__", "assess", "write_reports"]
