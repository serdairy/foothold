"""Parse TypeScript and JavaScript into Module records and raw import edges.

Uses tree-sitter, which parses without executing. The grammars are an optional
dependency: `pip install foothold[js]`. A repository with no JavaScript in it
should not pay for them.

The hard part is not parsing, it is resolution. `./utils` may mean `utils.ts`,
`utils.tsx`, `utils/index.ts` or several other things, and the answer depends on
which files exist. Resolution therefore happens after every file has been seen,
against the real listing — never by guessing.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from foothold.cache import ParseCache, ParsedFile, RawImport, digest
from foothold.models import Edge, Module

EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
# Order matters: a bare `./utils` prefers utils.ts over utils.js when both exist,
# which is what tsc and every bundler do.
RESOLVE_ORDER = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
# Declaration files are skipped: `types.d.ts` and `types.ts` would collapse to
# one node, and a newcomer does not start with a file of type stubs.
DECLARATION_SUFFIX = ".d.ts"
# TypeScript's ESM rules require the *output* extension in the specifier, so
# `./create.js` is written in a file that is actually `create.ts`. Without this,
# a modern TypeScript project resolves to nothing at all: got has 79 files and
# produced zero edges before this table existed.
REWRITES = {".js": (".ts", ".tsx"), ".mjs": (".mts",), ".cjs": (".cts",), ".jsx": (".tsx",)}
INDEX_NAMES = tuple(f"index{ext}" for ext in RESOLVE_ORDER)

TEST_MARKERS = (".test.", ".spec.", "__tests__/", "__mocks__/")
TEST_DIRS = ("test/", "tests/", "e2e/", "cypress/")


class ParserUnavailableError(RuntimeError):
    """tree-sitter or its grammars are not installed."""


@dataclass(frozen=True)
class _Grammars:
    typescript: Any
    tsx: Any
    javascript: Any


def _load_grammars() -> _Grammars:
    try:
        import tree_sitter_javascript
        import tree_sitter_typescript
        from tree_sitter import Language, Parser
    except ModuleNotFoundError as exc:  # pragma: no cover - exercised by the CLI hint
        raise ParserUnavailableError(
            "TypeScript and JavaScript support needs the grammars: pip install 'foothold[js]'"
        ) from exc
    return _Grammars(
        typescript=Parser(Language(tree_sitter_typescript.language_typescript())),
        tsx=Parser(Language(tree_sitter_typescript.language_tsx())),
        javascript=Parser(Language(tree_sitter_javascript.language())),
    )


def available() -> bool:
    try:
        _load_grammars()
    except ParserUnavailableError:
        return False
    return True


def is_test(rel: str) -> bool:
    lowered = rel.lower()
    return any(m in lowered for m in TEST_MARKERS) or any(
        lowered == d[:-1] or lowered.startswith(d) or f"/{d}" in lowered for d in TEST_DIRS
    )


def module_name(rel: str) -> str:
    """`src/utils.ts` -> `src/utils`; `src/index.ts` -> `src`.

    Dropping the extension is what makes `./utils` and `./utils.js` the same
    node. Dropping `index` mirrors how a directory import resolves.
    """
    path = Path(rel)
    # Longest first, so `.mts` is not matched as `.ts`.
    for ext in sorted(RESOLVE_ORDER, key=len, reverse=True):
        if rel.endswith(ext):
            path = Path(rel[: -len(ext)])
            break
    else:
        path = path.with_suffix("")
    if path.name == "index":
        parent = path.parent.as_posix()
        return "" if parent == "." else parent
    return path.as_posix()


FUNCTION_NODES = {
    "function_declaration",
    "function_expression",
    "arrow_function",
    "method_definition",
    "generator_function_declaration",
}
DECLARATION_NAMES = {
    "function_declaration": "identifier",
    "class_declaration": "type_identifier",
    "generator_function_declaration": "identifier",
}


def _text(source: bytes, node: Any) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _specifier(source: bytes, node: Any) -> str | None:
    for child in node.children:
        if child.type == "string":
            return _text(source, child).strip("\"'`")
    return None


def _is_type_only(node: Any) -> bool:
    return any(child.type == "type" for child in node.children)


def _collect_imports(source: bytes, node: Any, kind: str, out: list[RawImport]) -> None:
    node_type = node.type
    if node_type in ("import_statement", "export_statement"):
        spec = _specifier(source, node)
        if spec:
            # A re-export: nothing further down to look at.
            resolved_kind = "type" if kind == "runtime" and _is_type_only(node) else kind
            out.append(RawImport(lineno=node.start_point[0] + 1, module=spec, kind=resolved_kind))
            return
        # `export async function load() { await import(...) }` is also an
        # export_statement. Returning here skipped the body of every exported
        # function, and with it every import inside one.
    if node_type == "call_expression":
        callee = node.children[0] if node.children else None
        name = callee.type if callee is not None else ""
        text = _text(source, callee) if callee is not None else ""
        if name == "import" or text == "require":
            args = node.children[1] if len(node.children) > 1 else None
            spec = _specifier(source, args) if args is not None else None
            if spec:
                # A dynamic import at module level still runs on import; inside a
                # function it does not. The context already knows which.
                out.append(RawImport(lineno=node.start_point[0] + 1, module=spec, kind=kind))
    inner = "deferred" if node_type in FUNCTION_NODES else kind
    for child in node.children:
        _collect_imports(source, child, inner, out)


def _exported_names(source: bytes, root: Any) -> tuple[str, ...]:
    names: list[str] = []
    for node in root.children:
        if node.type != "export_statement":
            continue
        for child in node.children:
            field = DECLARATION_NAMES.get(child.type)
            if field:
                for sub in child.children:
                    if sub.type == field:
                        names.append(_text(source, sub))
                        break
            elif child.type == "lexical_declaration":
                for declarator in child.children:
                    if declarator.type == "variable_declarator" and declarator.children:
                        names.append(_text(source, declarator.children[0]))
            elif child.type == "export_clause":
                # `export {a, b}` and `export {a as b}`: the exported name is what
                # the outside world sees, so take the alias when there is one.
                for spec in child.children:
                    if spec.type != "export_specifier":
                        continue
                    parts = [
                        c for c in spec.children if c.type in ("identifier", "type_identifier")
                    ]
                    if parts:
                        names.append(_text(source, parts[-1]))
            elif child.type in ("interface_declaration", "type_alias_declaration"):
                for sub in child.children:
                    if sub.type == "type_identifier":
                        names.append(_text(source, sub))
                        break
    return tuple(dict.fromkeys(names))


def _leading_comment(source: bytes, root: Any) -> str | None:
    """The file's opening block comment, cleaned of its comment syntax."""
    if not root.children or root.children[0].type != "comment":
        return None
    raw = _text(source, root.children[0])
    if not raw.startswith("/*"):
        return None
    lines = []
    for line in raw.strip("/*").strip("*/").splitlines():
        cleaned = line.strip().lstrip("*").strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines) or None


def _parser_for(rel: str, grammars: _Grammars) -> Any:
    if rel.endswith(".tsx"):
        return grammars.tsx
    if rel.endswith((".ts", ".mts", ".cts")):
        return grammars.typescript
    return grammars.javascript


def extract(source_text: str, rel: str, grammars: _Grammars) -> ParsedFile:
    source = source_text.encode("utf-8", errors="replace")
    tree = _parser_for(rel, grammars).parse(source)
    root = tree.root_node
    imports: list[RawImport] = []
    _collect_imports(source, root, "runtime", imports)
    statements = [c for c in root.children if c.type != "comment"]
    return ParsedFile(
        loc=source_text.count("\n") + 1,
        defines=_exported_names(source, root),
        docstring=_leading_comment(source, root),
        imports=tuple(imports),
        statements=len(statements),
    )


def _normalise(base: Path, specifier: str) -> str:
    """Join a relative specifier to the importing file's directory."""
    parts: list[str] = []
    for part in (base / specifier).parts:
        if part == ".":
            continue
        if part == ".." and parts:
            parts.pop()
        elif part != "..":
            parts.append(part)
    return "/".join(parts)


def resolve(specifier: str, importer: str, files: set[str]) -> str | None:
    """Resolve an import specifier against the files that actually exist.

    Returns a module name, or None when the target is external or missing.
    Bare specifiers (`react`, `node:path`) are external by definition; a
    `tsconfig.json` path alias would make some of them internal, and that is a
    documented gap rather than a guess.
    """
    if not specifier.startswith("."):
        return None
    target = _normalise(Path(importer).parent, specifier)
    if not target:
        return None
    if target in files:
        return module_name(target)
    for written, actual in REWRITES.items():
        if target.endswith(written):
            stem = target[: -len(written)]
            for ext in actual:
                if f"{stem}{ext}" in files:
                    return module_name(f"{stem}{ext}")
    for ext in RESOLVE_ORDER:
        if f"{target}{ext}" in files:
            return module_name(f"{target}{ext}")
    for index in INDEX_NAMES:
        if f"{target}/{index}" in files:
            return module_name(f"{target}/{index}")
    return None


def collect(
    root: Path, excludes: tuple[str, ...], cache: ParseCache | None = None
) -> tuple[dict[str, Module], list[Edge]]:
    """Parse every TypeScript and JavaScript file, then resolve between them."""
    cache = cache or ParseCache(root, enabled=False)
    paths: list[str] = []
    resolved_root = root.resolve()
    for file in sorted(root.rglob("*")):
        if file.suffix not in EXTENSIONS or not file.is_file():
            continue
        if file.name.endswith(DECLARATION_SUFFIX):
            continue
        rel = file.relative_to(root).as_posix()
        if any(part in excludes for part in Path(rel).parts):
            continue
        try:
            if not file.resolve().is_relative_to(resolved_root):
                continue
        except (OSError, RuntimeError):
            continue
        paths.append(rel)
    if not paths:
        return {}, []

    grammars = _load_grammars()
    files = set(paths)
    parsed_files: dict[str, ParsedFile] = {}
    for rel in paths:
        try:
            raw = (root / rel).read_bytes()
        except OSError:
            continue
        key = digest(raw)
        parsed = cache.get(key)
        if parsed is None:
            try:
                parsed = extract(raw.decode("utf-8", errors="replace"), rel, grammars)
            except (ValueError, RecursionError):
                continue
            cache.put(key, parsed)
        parsed_files[rel] = parsed

    modules: dict[str, Module] = {}
    for rel, parsed in parsed_files.items():
        name = module_name(rel)
        if not name:
            name = Path(rel).stem
        modules[name] = Module(
            path=rel,
            module=name,
            loc=parsed.loc,
            is_test=is_test(rel),
            is_package_init=Path(rel).stem == "index",
            defines=parsed.defines,
            docstring=parsed.docstring,
            statements=parsed.statements,
        )

    edges: list[Edge] = []
    for rel, parsed in parsed_files.items():
        src = module_name(rel) or Path(rel).stem
        for imp in parsed.imports:
            if not imp.module:
                continue
            dst = resolve(imp.module, rel, files)
            if dst is None or dst == src:
                continue
            edges.append(Edge(src, dst, imp.lineno, imp.kind))
    return modules, edges
