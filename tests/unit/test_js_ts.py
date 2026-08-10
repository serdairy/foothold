"""TypeScript and JavaScript: parsing is easy, resolution is where it goes wrong."""

from __future__ import annotations

from pathlib import Path

import pytest

from foothold.analyze import analyze
from foothold.collectors import js_ts

pytestmark = pytest.mark.skipif(
    not js_ts.available(), reason="tree-sitter grammars are an optional dependency"
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "minits"


@pytest.fixture
def minits() -> Path:
    return FIXTURE


def test_a_js_specifier_resolves_to_the_typescript_file_behind_it():
    """`./create.js` in a file that is really `create.ts` is not a mistake, it is
    what TypeScript's ESM rules require. Missing this produced zero edges on a
    real repository with 79 source files.
    """
    files = {"src/create.ts", "src/legacy.mts", "src/view.tsx"}

    assert js_ts.resolve("./create.js", "src/index.ts", files) == "src/create"
    assert js_ts.resolve("./legacy.mjs", "src/index.ts", files) == "src/legacy"
    assert js_ts.resolve("./view.jsx", "src/index.ts", files) == "src/view"


def test_a_directory_import_resolves_through_index():
    files = {"src/util/index.ts", "src/util/helper.ts"}

    assert js_ts.resolve("./util", "src/index.ts", files) == "src/util"
    assert js_ts.resolve("../util", "src/core/engine.ts", files) == "src/util"


def test_bare_specifiers_are_external():
    files = {"src/index.ts"}

    assert js_ts.resolve("react", "src/index.ts", files) is None
    assert js_ts.resolve("node:path", "src/index.ts", files) is None
    assert js_ts.resolve("@scope/pkg", "src/index.ts", files) is None


def test_an_unresolvable_relative_import_is_dropped_not_guessed():
    assert js_ts.resolve("./missing", "src/index.ts", {"src/index.ts"}) is None


def test_module_names_drop_the_extension_and_the_index():
    assert js_ts.module_name("src/utils.ts") == "src/utils"
    assert js_ts.module_name("src/util/index.tsx") == "src/util"
    assert js_ts.module_name("src/a.mts") == "src/a"


def test_the_fixture_graph_is_what_the_imports_say(minits):
    modules, edges = js_ts.collect(minits, ("node_modules",))
    pairs = {(e.src, e.dst) for e in edges}

    assert "src" in modules  # src/index.ts
    assert ("src", "src/core/engine") in pairs
    assert ("src/core/engine", "src/util") in pairs


def test_import_type_is_not_a_runtime_edge(minits):
    _, edges = js_ts.collect(minits, ("node_modules",))
    kinds = {(e.src, e.dst): e.kind for e in edges}

    assert kinds[("src", "src/core/types")] == "type"
    assert kinds[("src", "src/core/engine")] == "runtime"


def test_a_dynamic_import_inside_a_function_is_deferred(minits):
    _, edges = js_ts.collect(minits, ("node_modules",))
    kinds = {(e.src, e.dst): e.kind for e in edges}

    assert kinds[("src/lazy", "src/core/engine")] == "deferred"


def test_test_files_are_recognised(minits):
    modules, _ = js_ts.collect(minits, ("node_modules",))

    assert modules["__tests__/index.test"].is_test
    assert not modules["src/core/engine"].is_test


def test_exports_and_the_leading_comment_are_captured(minits):
    modules, _ = js_ts.collect(minits, ("node_modules",))
    index = modules["src"]

    assert "start" in index.defines
    assert "VERSION" in index.defines
    assert index.docstring is not None
    assert "entry point" in index.docstring


def test_analyze_ranks_a_typescript_project(minits):
    repo = analyze(minits, use_cache=False)
    ranked = [s.path for s in repo.scores]

    # Six files is too few for the ordering at the top to mean anything; what has
    # to hold is that the graph was built at all and that leaves sink.
    assert len(ranked) == 6
    assert ranked.index("src/core/engine.ts") < ranked.index("src/lazy.ts")
    assert ranked[-1] in {"src/lazy.ts", "src/app.jsx"}
    assert repo.cycles == []
