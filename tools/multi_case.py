"""Analyses the resource models with several concurrent cases that share the same resources.

For k = 1, 2, 3 cases: states, deadlocks and verdict of the original net, and of the net repaired with control
places (siphons found in the k-case net). Includes a model that is sound for one case but deadlocks for two.
Writes results/multi_case.csv. Run: python tools/multi_case.py
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.bpmn_parser import parse_bpmn  # noqa: E402
from src.transformer import bpmn_to_petri  # noqa: E402
from src.reachability import analyse  # noqa: E402
from src.siphons import problem_siphons  # noqa: E402
from src.prevention import add_monitors, permissiveness  # noqa: E402
from src.structural import check  # noqa: E402

CASES = (1, 2, 3)
MODELS = ["M5_resource_deadlock", "M5_fixed", "D4_hospital_admission", "M6_full_timed", "C1_fixed"]


def two_case_model():
    """A patient takes a bed then a doctor, frees both, and later takes a doctor then a bed.
    One case never blocks itself; two cases can each hold what the other needs."""
    steps = [("bed1", "Reserve bed", "acquire: bed"), ("doc1", "Book doctor", "acquire: doctor"),
             ("exam", "Examination", "release: bed, doctor"), ("doc2", "Book doctor again", "acquire: doctor"),
             ("bed2", "Reserve bed again", "acquire: bed"), ("treat", "Treatment", "release: bed, doctor")]
    els = ['<startEvent id="s"/>', '<endEvent id="e"/>'] + [
        f'<task id="{i}" name="{n}"><documentation>{d}</documentation></task>' for i, n, d in steps]
    order = ["s"] + [i for i, _, _ in steps] + ["e"]
    flows = "".join(f'<sequenceFlow id="f{k}" sourceRef="{a}" targetRef="{b}"/>' for k, (a, b) in enumerate(zip(order, order[1:])))
    return ('<?xml version="1.0" encoding="UTF-8"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" '
            'id="d"><process id="p" name="Ward visits"><documentation>resources: bed=1, doctor=1</documentation>'
            + "".join(els) + flows + "</process></definitions>")


def rows_for(name, xml):
    model = parse_bpmn(xml)
    base = bpmn_to_petri(model)
    patterns = " ".join(sorted({i["code"] for i in check(model)})) or "-"
    out = []
    for k in CASES:
        net = base.for_cases(k)
        r = analyse(net)
        row = {"Model": name, "Cases": k, "States": r["states"], "Deadlocks": len(r["deadlocks"]),
               "Verdict": r["verdict"], "Patterns": patterns}
        siph = problem_siphons(net, r["dead_markings"]) if r["deadlocks"] else []
        if siph:
            fixed, mons = add_monitors(net, siph)
            fr = analyse(fixed)
            pm = permissiveness(net, r, fixed, fr)
            row.update({"Control places": len(mons), "Verdict after control": fr["verdict"],
                        "Good states kept": f"{pm['kept']}/{pm['good_states']}"})
        out.append(row)
    return out


def main():
    rows = []
    for name in MODELS:
        rows += rows_for(name, (ROOT / "models" / f"{name}.bpmn").read_text(encoding="utf-8"))
    rows += rows_for("Ward visits (two-case example)", two_case_model())
    fields = ["Model", "Cases", "States", "Deadlocks", "Verdict", "Patterns", "Control places",
              "Verdict after control", "Good states kept"]
    with open(ROOT / "results" / "multi_case.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(" | ".join(f"{k}: {r.get(k, '-')}" for k in fields))


if __name__ == "__main__":
    main()
