"""Does the ranking predict where the work actually happens?

No hand-written ground truth exists for "which files matter" — that is why the
tool exists. So the benchmark asks a question git can answer on its own: cut the
history at a date, rank using only what was knowable then, and measure how much
of the work done afterwards lands in the top N.

Churn is one of the four ranking terms, so predicting future edits from past
edits is partly circular. That is why every run also scores three baselines and
a churn-free ablation. A result that does not beat "the biggest files" is not a
result.
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foothold.analyze import analyze
from foothold.config import Config, Weights

CUTOFF = "3 months ago"
HORIZON_LABEL = "3 months"
TOP_N = 20
# Below this, the top 20 is a quarter of the repository and every method scores
# near 100% — including random. The question "which 20 files of many" only means
# something when there are many.
MIN_MODULES = 80
WORK = Path("/tmp/foothold-bench")


def git(root: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=600, check=False
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip()[:200]}")
    return proc.stdout


@dataclass
class Result:
    repo: str
    modules: int
    ranked_total: int
    changed_after: int
    changed_lines: int
    share_foothold: float
    share_no_churn: float
    share_biggest: float
    share_churn_only: float
    share_random: float

    def rates(self) -> dict[str, float]:
        return {
            "foothold": self.share_foothold,
            "no_churn": self.share_no_churn,
            "biggest": self.share_biggest,
            "churn_only": self.share_churn_only,
            "random": self.share_random,
        }


def clone(url: str, dest: Path) -> bool:
    if dest.exists():
        shutil.rmtree(dest)
    proc = subprocess.run(
        ["git", "clone", "--quiet", "--shallow-since=30 months ago", url, str(dest)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    return proc.returncode == 0


def evaluate(repo_name: str, root: Path, rng: random.Random) -> Result | None:
    head = git(root, "rev-parse", "HEAD").strip()
    past = git(root, "rev-list", "-1", f"--before={CUTOFF}", head).strip()
    if not past or past == head:
        return None

    # How much work happened in each file between the cutoff and today.
    #
    # Counting files touched turned out to measure almost nothing: in an active
    # repository nearly every substantial file is touched within three months,
    # and the metric is capped at TOP_N / changed anyway, so every method scored
    # near the same ceiling. Lines changed says where the work concentrated.
    after: dict[str, int] = {}
    for line in git(root, "log", "--numstat", "--pretty=format:", f"{past}..{head}").splitlines():
        parts = line.split("\t")
        if len(parts) != 3 or not parts[2].endswith(".py"):
            continue
        added, removed, path = parts
        if added == "-" or removed == "-":
            continue
        after[path] = after.get(path, 0) + int(added) + int(removed)
    git(root, "checkout", "--quiet", past)
    try:
        repo = analyze(root, use_cache=False)
        if len(repo.scores) < MIN_MODULES:
            return None
        ranked = [s.path for s in repo.scores[:TOP_N]]

        no_churn_cfg = Config(weights=Weights(centrality=0.60, churn=0.0, fan_in=0.25, size=0.15))
        ablated = [s.path for s in analyze(root, no_churn_cfg, use_cache=False).scores[:TOP_N]]

        # Only files that existed at the cutoff can be predicted from it.
        known = {s.path for s in repo.scores}
        target = {path: lines for path, lines in after.items() if path in known}
        total_lines = sum(target.values())
        if len(target) < 5 or total_lines < 200:
            return None

        def share(selection: list[str]) -> float:
            return sum(target.get(p, 0) for p in selection) / total_lines

        biggest = [s.path for s in sorted(repo.scores, key=lambda s: -s.loc)[:TOP_N]]
        churn_only = [s.path for s in sorted(repo.scores, key=lambda s: -s.churn)[:TOP_N]]
        trials = [share(rng.sample(sorted(known), min(TOP_N, len(known)))) for _ in range(50)]
        return Result(
            repo=repo_name,
            modules=len(repo.modules),
            ranked_total=len(repo.scores),
            changed_after=len(target),
            changed_lines=total_lines,
            share_foothold=share(ranked),
            share_no_churn=share(ablated),
            share_biggest=share(biggest),
            share_churn_only=share(churn_only),
            share_random=sum(trials) / len(trials),
        )
    finally:
        git(root, "checkout", "--quiet", head, check=False)


def main() -> None:
    repos = [line.strip() for line in Path(sys.argv[1]).read_text().splitlines() if line.strip()]
    out = Path(sys.argv[2])
    WORK.mkdir(parents=True, exist_ok=True)
    rng = random.Random(0)
    results: list[dict[str, object]] = []
    if out.exists():
        results = json.loads(out.read_text())
    done = {r["repo"] for r in results}

    for full in repos:
        if full in done:
            continue
        dest = WORK / full.replace("/", "__")
        print(f"→ {full}", flush=True)
        if not clone(f"https://github.com/{full}.git", dest):
            print("   clone failed", flush=True)
            continue
        try:
            result = evaluate(full, dest, rng)
        except Exception as exc:
            print(f"   skipped: {type(exc).__name__}: {exc}"[:160], flush=True)
            result = None
        shutil.rmtree(dest, ignore_errors=True)
        if result is None:
            print("   skipped: too small, or too little changed since the cutoff", flush=True)
            continue
        results.append(asdict(result))
        out.write_text(json.dumps(results, indent=1))
        r = result.rates()
        print(
            f"   {result.ranked_total:5} files · {result.changed_after:4} changed · "
            f"foothold {r['foothold']:.0%} · no-churn {r['no_churn']:.0%} · "
            f"biggest {r['biggest']:.0%} · churn {r['churn_only']:.0%} · random {r['random']:.0%}",
            flush=True,
        )


if __name__ == "__main__":
    main()
