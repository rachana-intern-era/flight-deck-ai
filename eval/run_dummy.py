"""Score the dummy executive question sets with the production classifier (three voters, no LLM).

    python ../eval/run_dummy.py                 # both sets
    python ../eval/run_dummy.py --set tune      # only the tuning set

dummy_exec_tune.csv  : executive-style questions used to find and fix vocabulary gaps
dummy_exec_blind.csv : written before tuning and never used for it; the fair estimate
Writes eval/dummy_report.md.
"""
import argparse
import csv
from pathlib import Path

from run_benchmark import ROOT, as_of_date, run_mode, summarize

SETS = {"tune": "dummy_exec_tune.csv", "blind": "dummy_exec_blind.csv"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["tune", "blind", "both"], default="both")
    args = ap.parse_args()
    names = ["tune", "blind"] if args.set == "both" else [args.set]
    as_of = as_of_date()
    lines = ["# Dummy executive question sets", "",
             "Production classifier (regex + TF-IDF/LSA + trained embedding classifier, no LLM). "
             "A \"Did you mean…?\" whose first option is right counts as correct (one tap).", ""]
    for name in names:
        rows = list(csv.DictReader(open(ROOT / SETS[name])))
        res = run_mode(rows, "three_voters", as_of)
        s = summarize(res)
        sup = [r for r in res if r["category"] not in ("ambiguous", "unsupported")]
        direct = sum(1 for r in sup if r["correct"] and not r["confirmed"])
        print(f"{name:5} n={s['n']:3}  overall {s['overall_acc']:5.1f}%  supported {s['supported_acc']:5.1f}%  "
              f"answered directly {direct}/{len(sup)}  needed a confirm tap {s['confirm_rate']:.0f}%  "
              f"unsupported safe {s['unsupported_acc']:.0f}%  numbers shown for unsupported {s['unsupported_answered_with_numbers']}")
        lines += [f"## {name} set ({s['n']} questions)", "",
                  f"- Overall {s['overall_acc']:.1f}%, supported {s['supported_acc']:.1f}%",
                  f"- Answered directly: {direct} of {len(sup)} supported; confirm tap needed: {s['confirm_rate']:.0f}%",
                  f"- Unsupported handled safely: {s['unsupported_acc']:.0f}% (numbers shown: {s['unsupported_answered_with_numbers']})", ""]
        misses = [r for r in res if not r["correct"]]
        if misses:
            lines += ["| Question | Expected | Got | Confidence |", "|---|---|---|---|"]
            for r in misses:
                print(f"   MISS {r['utterance']!r}: expected {r['expected_route']} {r['expected_question_id']} "
                      f"{r['expected_params']} -> {r['got_route']} {r['got_question_id']} {r['got_params']} ({r['confidence']})")
                lines.append(f"| {r['utterance']} | {r['expected_route']} {r['expected_question_id']} {r['expected_params']} | "
                             f"{r['got_route']} {r['got_question_id']} | {r['confidence']} |")
            lines.append("")
    Path(ROOT / "dummy_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {ROOT / 'dummy_report.md'}")


if __name__ == "__main__":
    main()