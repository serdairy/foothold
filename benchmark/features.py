"""Dump the ranking's inputs per file, so weights can be fitted from data.

The first benchmark could only answer "is this weighting better than that one"
by cloning fifty repositories again. Recording the features once turns weight
fitting into arithmetic over a JSON file, which is the difference between an
experiment you run and an experiment you argue about.

Each row is one source file at the cutoff commit:

    pagerank, churn, fan_in, loc   — the four ranking terms, already normalised
    future_lines                   — lines changed in it after the cutoff
    future_rate                    — those lines divided by the file's size

`future_rate` exists because `future_lines` structurally favours large files: a
3,000-line module accumulates more edited lines than a 50-line one whatever its
importance. Judging a size term by a size-shaped metric is not a judgement.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from run import CUTOFF, MIN_MODULES, WORK, clone, git  # noqa: E402

from foothold.analyze import analyze  # noqa: E402


def features_for(repo_name: str, root: Path) -> dict[str, object] | None:
    head = git(root, "rev-parse", "HEAD").strip()
    past = git(root, "rev-list", "-1", f"--before={CUTOFF}", head).strip()
    if not past or past == head:
        return None

    future: dict[str, int] = {}
    for line in git(root, "log", "--numstat", "--pretty=format:", f"{past}..{head}").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, removed, path = parts
        if added == "-" or removed == "-":
            continue
        future[path] = future.get(path, 0) + int(added) + int(removed)

    git(root, "checkout", "--quiet", past)
    try:
        repo = analyze(root, use_cache=False)
        if len(repo.scores) < MIN_MODULES:
            return None
        # Score already carries the normalised centrality and churn terms, so the
        # recorded features are exactly what the ranking saw.
        rows = [
            {
                "path": score.path,
                "pagerank": score.centrality,
                "churn": score.churn,
                "fan_in": score.fan_in,
                "loc": score.loc,
                "future_lines": future.get(score.path, 0),
            }
            for score in repo.scores
        ]
        if sum(r["future_lines"] for r in rows) < 200:
            return None
        return {"repo": repo_name, "files": rows}
    finally:
        git(root, "checkout", "--quiet", head, check=False)


def main() -> None:
    repos = [line.strip() for line in Path(sys.argv[1]).read_text().splitlines() if line.strip()]
    out = Path(sys.argv[2])
    WORK.mkdir(parents=True, exist_ok=True)
    collected: list[dict[str, object]] = []
    if out.exists() and out.stat().st_size:
        collected = json.loads(out.read_text())
    done = {r["repo"] for r in collected}

    for full in repos:
        if full in done:
            continue
        dest = WORK / full.replace("/", "__")
        print(f"→ {full}", flush=True)
        if not clone(f"https://github.com/{full}.git", dest):
            print("   clone failed", flush=True)
            continue
        try:
            row = features_for(full, dest)
        except Exception as exc:  # noqa: BLE001
            print(f"   skipped: {type(exc).__name__}: {exc}"[:160], flush=True)
            row = None
        shutil.rmtree(dest, ignore_errors=True)
        if row is None:
            print("   skipped: too small, or too little changed", flush=True)
            continue
        collected.append(row)
        out.write_text(json.dumps(collected))
        print(f"   {len(row['files'])} files recorded", flush=True)


if __name__ == "__main__":
    main()
