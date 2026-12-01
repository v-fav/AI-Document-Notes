from __future__ import annotations
import json
import sys
from pathlib import Path


def load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: python eval/compare.py BASELINE.json CANDIDATE.json")
        return 2
    baseline, candidate = map(load, sys.argv[1:])
    def per_case(report):
        out = {}
        for item in report.get("cases", []):
            out.setdefault(item["id"], []).append(bool(item.get("passed")))
        return {key: all(values) for key, values in out.items()}
    old, new = per_case(baseline), per_case(candidate)
    regressions = sorted(key for key in old.keys() & new.keys() if old[key] and not new[key])
    improvements = sorted(key for key in old.keys() & new.keys() if not old[key] and new[key])
    print(json.dumps({
        "baseline": baseline.get("label"), "candidate": candidate.get("label"),
        "baseline_pass_k": sum(old.values()), "baseline_cases": len(old),
        "candidate_pass_k": sum(new.values()), "candidate_cases": len(new),
        "regressions": regressions, "improvements": improvements,
        "new_cases": sorted(new.keys() - old.keys()), "removed_cases": sorted(old.keys() - new.keys()),
    }, ensure_ascii=False, indent=2))
    return 1 if regressions else 0

if __name__ == "__main__":
    raise SystemExit(main())
