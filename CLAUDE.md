# Working on foothold

Foothold ranks the files that hold a repository together, using the in-project
import graph weighted by git churn, and writes a reading path from that ranking.
Python, TypeScript and JavaScript. No model is required for anything except
`--narrate` and `explain`.

## Before every push

CI runs all four and fails on any of them. Running only the first two is how a
formatting-only failure reached CI once already:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

## Releasing

Use `gh`, not the web form. GitHub's release form has answered
"There was an error creating your Release" on every attempt since v0.2.2, on
both creation and editing; `gh release create` has worked every time.

```bash
# 1. bump the version first — the tag and pyproject must agree, or the build
#    republishes the previous version and PyPI rejects the duplicate
# 2. commit, push, wait for CI
gh release create vX.Y.Z --title vX.Y.Z --notes-file ../foothold-release-notes-vX.Y.Z.md --latest
```

The tag triggers `release.yml`, which publishes to PyPI through trusted
publishing. PyPI's index serves the previous version for about a minute after a
successful publish — that is cache, not failure. Verify with
`pip download foothold==X.Y.Z --no-cache-dir`.

The Marketplace listing follows the latest release on its own; no extra step.

## Architecture

- `collectors/python_ast.py` — stdlib `ast`, never imports the analysed code.
- `collectors/js_ts.py` — tree-sitter, optional dependency (`foothold[js]`).
  Resolution happens against the real file listing, never by guessing.
- `cache.py` — content-addressed by SHA-256 of the file's bytes. Stores only
  path-independent facts, so a renamed file cannot carry a stale answer.
  Bump `CACHE_FORMAT` whenever the stored shape or the parser's output changes.
- `graph/build.py` — `find_cycles` uses runtime edges only.
- `graph/rank.py` — the weighted score. See the open question below.
- `focus.py` — `--since`: what a diff touched, and what imports it.

## Rules learned the hard way

**An import that does not run cannot close a cycle.** `if TYPE_CHECKING:`,
function-local imports and `if __name__ == "__main__":` blocks are how Python
projects break cycles deliberately. Counting them reported ten cycles in
highway-env, which has none, and ten in rich, all demo blocks. Edges carry a
`kind` for this reason.

**Ask git for paths relative to the directory being analysed.** Both `git log`
and `git diff` need `--relative`. Without it, analysing a subdirectory scored
906 django files with churn on none of them — 30% of the ranking weight, gone,
silently.

**Refuse a ref that starts with a dash.** `--since=--output=/tmp/x` made
`git diff` write a file wherever the caller pointed it.

**Skip files that resolve outside the analysed root.** A symlink pointing out of
the repository put an unrelated file's contents into the map, the cache and,
with the action's `comment` input, a public pull request comment.

**Never interpolate `${{ }}` inside a `run:` block in `action.yml`.** GitHub
substitutes those into the script text before bash sees it. Pass values through
`env:` and quote them.

**Verify a claim against the source before publishing it.** Every number in an
issue, a release note or a README is checkable by the reader in one minute. Two
false claims were caught in a draft issue to another project's maintainers by
doing this; both would have been embarrassing and one led to finding a real bug.

## Open question, currently unanswered

The ranking weights — `0.45·pagerank + 0.30·churn + 0.15·fan-in + 0.10·log(loc)`
— were chosen by judgement, not measurement. The benchmark in `benchmark/` cuts
each repository's history at a date, ranks on what was knowable then, and
measures how much later work lands in the top 20. On 22 repositories the shipped
weighting reached 38% where "the biggest files" reached 47% and "churn alone"
reached 46%; the graph-free ablation reached 28%.

That metric counts changed lines, which structurally favours large files, so it
is not the last word — but there is currently **no measurement showing the graph
term helps**, and that is the most important open question in the project.
`benchmark/features.py` records per-file features and `benchmark/fit.py` fits
weights to them, so this can be settled with arithmetic rather than opinion.

Do not describe the ranking as proven until it is.
