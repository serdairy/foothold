from pathlib import Path

from foothold.cache import ParseCache
from foothold.collectors.git_history import changed_paths, churn_by_path
from foothold.collectors.markers import collect_markers
from foothold.collectors.python_ast import collect_modules
from foothold.models import Edge, Module


def collect_js_ts(
    root: Path, excludes: tuple[str, ...], cache: ParseCache | None = None
) -> tuple[dict[str, Module], list[Edge]]:
    """TypeScript and JavaScript, if the optional grammars are installed.

    Importing the collector is deferred so that a Python-only install never pays
    for tree-sitter, and never fails because of it.
    """
    from foothold.collectors import js_ts

    try:
        return js_ts.collect(root, excludes, cache)
    except js_ts.ParserUnavailableError:
        return {}, []


__all__ = [
    "changed_paths",
    "churn_by_path",
    "collect_js_ts",
    "collect_markers",
    "collect_modules",
]
