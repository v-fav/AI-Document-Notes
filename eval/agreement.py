from __future__ import annotations
import argparse, csv, json
from pathlib import Path


def main() -> int:
    parser=argparse.ArgumentParser(description="Cohen's kappa for human-vs-judge binary labels")
    parser.add_argument("csv_file", nargs="?", default="eval/human_labels_template.csv")
    parser.add_argument("--min-pairs", type=int, default=10)
    args=parser.parse_args()
    rows=[]
    with Path(args.csv_file).open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("human_pass") in {"0","1"} and row.get("judge_pass") in {"0","1"}:
                rows.append((int(row["human_pass"]),int(row["judge_pass"])))
    if len(rows)<args.min_pairs:
        print(json.dumps({"pairs":len(rows),"required":args.min_pairs,"status":"not_calibrated","message":"Потрібно розмітити щонайменше 10–20 прикладів."},ensure_ascii=False,indent=2))
        return 2
    n=len(rows); observed=sum(a==b for a,b in rows)/n
    human_1=sum(a for a,_ in rows)/n; judge_1=sum(b for _,b in rows)/n
    expected=human_1*judge_1+(1-human_1)*(1-judge_1)
    kappa=1.0 if expected==1.0 and observed==1.0 else ((observed-expected)/(1-expected) if expected!=1 else 0.0)
    print(json.dumps({"pairs":n,"observed_agreement":round(observed,4),"expected_agreement":round(expected,4),"cohens_kappa":round(kappa,4),"status":"calculated","interpretation":"Use project-specific acceptance criteria; do not treat kappa alone as proof of judge validity."},ensure_ascii=False,indent=2))
    return 0
if __name__=="__main__": raise SystemExit(main())
