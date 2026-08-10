"""Foothold: turn an unfamiliar repository into a reading path."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Single source of truth. Reading it from package metadata is what stops the
    # number drifting from pyproject.toml, which is exactly what happened in v0.1.1.
    __version__ = version("foothold")
except PackageNotFoundError:  # pragma: no cover - only when run from a source tree
    # Running out of a checkout without installing: importing must still work,
    # or every contributor meets a traceback before they meet the tool.
    __version__ = "0+source"
