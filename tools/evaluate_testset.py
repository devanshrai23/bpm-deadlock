"""Evaluates the tool on the labelled test set made by tools/generate_testset.py.

Writes one row per model to results/<set>_results.csv and the summary tables to results/<set>_summary.md.

    python tools/evaluate_testset.py                        # results/testset
    python tools/evaluate_testset.py results/testset_dev    # development set
Needs pm4py for the baseline.
"""
import csv
import multiprocessing as mp
import statistics
import sys
import time
import tracemalloc
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.bpmn_parser import parse_bpmn  # noqa: E402
from src.transformer import bpmn_to_petri  # noqa: E402
from src.reachability import analyse  # noqa: E402
from src.pipeline import run_pipeline  # noqa: E402

TESTSET = ROOT / "results" / "testset"
RUNS = 5                      # repetitions of the state-space analysis per model
PM4PY_TIMEOUT = 60            # seconds per model
SIZES = [("Small", 20, 60), ("Medium", 61, 100), ("Large", 101, 150)]
CLASSES = ["P1", "P2", "P3", "P4", "P5", "P6"]


def _pm4py_sound(path):
    warnings.filterwarnings("ignore")
    import pm4py
    net, im, fm = pm4py.convert_to_petri_net(pm4py.read_bpmn(str(path)))
    t0 = time.perf_counter()
    sound = bool(pm4py.check_soundness(net, im, fm)[0])
    return sound, (time.perf_counter() - t0) * 1000


def pm4py_verdict(pool, path):
    try:
        return pool.apply_async(_pm4py_sound, (path,)).get(PM4PY_TIMEOUT)
    except mp.TimeoutError:
        return "timeout", None
    except Exception as err:  # woflan refuses some nets
        return f"error: {type(err).__name__}", None


def control_flow_verdict(xml):
    """Our verdict with resources removed, to compare like with like against pm4py."""
    model = parse_bpmn(xml)
    model.resources = {}
    for n in model.nodes.values():
        for k in ("acquire", "release", "uses"):
            n.doc.pop(k, None)
    return analyse(bpmn_to_petri(model))["verdict"]


def diagnosis_nodes(out):
    """BPMN elements the state-space diagnosis points to (without the structural check)."""
    net, res = out["net"], out["result"]
    if res["dead_markings"]:
        nodes = {n for c in out["causes"] for n in c["bpmn_nodes"]}
        for c in out["causes"]:       # a token stuck after an element with no outgoing flow
            nodes |= {p.split("_", 1)[1] for p in c["highlight_places"] if net.places[p].kind == "stuck"}
        return nodes
    return {net.transitions[t].bpmn_id for t in res["dead_transitions"]}


def evaluate(row, pool, testset):
    path = testset / f"{row['model']}.bpmn"
    xml = path.read_text(encoding="utf-8")
    t0 = time.perf_counter()
    out = run_pipeline(xml)
    pipeline_ms = (time.perf_counter() - t0) * 1000
    net, res = out["net"], out["result"]

    times = [analyse(net)["time_ms"] for _ in range(RUNS)]
    tracemalloc.start()
    analyse(net)
    peak_kb = tracemalloc.get_traced_memory()[1] / 1024
    tracemalloc.stop()

    injected = set(row["injected_into"].split())
    issue_nodes = {n for i in out["issues"] for n in i["nodes"]}
    diag = diagnosis_nodes(out)
    shown = issue_nodes | {n for c in out["causes"] for n in c["bpmn_nodes"]}   # outlined in red in the app
    fix = out["fix"]
    fixed = fix and fix["result"]
    perm = fix and fix["permissiveness"]
    pm_sound, pm_ms = pm4py_verdict(pool, path)
    return {
        **row,
        "places": len(net.places), "transitions": len(net.transitions), "states": res["states"],
        "verdict": res["verdict"], "deadlocks": len(res["deadlocks"]), "improper": len(res["improper"]),
        "dead_transitions": len(res["dead_transitions"]),
        "patterns": " ".join(sorted({i["code"] for i in out["issues"]})) or "-",
        "struct_localized": bool(injected & issue_nodes) if injected else "",
        "diag_localized": bool(injected & diag) if injected else "",
        "shown_elements": len(shown),
        "auto_fix": "yes" if fixed else "no",
        "sound_after_fix": (fixed["sound"] if fixed else ""),
        "good_kept": f"{perm['kept']}/{perm['good_states']}" if perm else "",
        "unit_weights": perm["unit_weights"] if perm else "",
        "time_mean_ms": round(statistics.mean(times), 3), "time_sd_ms": round(statistics.stdev(times), 3),
        "pipeline_ms": round(pipeline_ms, 1), "peak_kb": round(peak_kb, 1),
        "ours_control_flow": control_flow_verdict(xml),
        "pm4py": pm_sound, "pm4py_ms": round(pm_ms, 1) if pm_ms is not None else "",
    }


def prf(tp, fp, fn, tn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f1, (tp + tn) / (tp + fp + fn + tn)


def confusion(rows, predicted_faulty):
    tp = sum(1 for r in rows if r["label"] == "faulty" and predicted_faulty(r))
    fn = sum(1 for r in rows if r["label"] == "faulty" and not predicted_faulty(r))
    fp = sum(1 for r in rows if r["label"] == "sound" and predicted_faulty(r))
    tn = sum(1 for r in rows if r["label"] == "sound" and not predicted_faulty(r))
    return tp, fp, fn, tn


def summary(rows, testset_name="the test set"):
    L = [f"# Evaluation of {testset_name}", "",
         f"{len(rows)} models: {sum(r['label'] == 'sound' for r in rows)} sound, "
         f"{sum(r['label'] == 'faulty' for r in rows)} with one injected defect "
         f"({len(rows) and min(int(r['elements']) for r in rows)}-{max(int(r['elements']) for r in rows)} elements). "
         f"State-space times are means over {RUNS} runs.", ""]

    # 1. detection at model level
    inconclusive = sum(r["verdict"] == "inconclusive" for r in rows)
    pm_done = [r for r in rows if r["pm4py"] in (True, False)]
    methods = [
        ("State-space analysis (ours)", rows, lambda r: r["verdict"] == "unsound"),
        ("Structural check P1-P6 (ours)", rows, lambda r: r["patterns"] != "-"),
        ("pm4py WOFLAN (control flow only)", pm_done, lambda r: r["pm4py"] is False),
    ]
    L += ["## Detection (ground truth: injected label)", "",
          "| Method | Models | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, rs, pred in methods:
        tp, fp, fn, tn = confusion(rs, pred)
        p, r, f1, acc = prf(tp, fp, fn, tn)
        L.append(f"| {name} | {len(rs)} | {tp} | {fp} | {fn} | {tn} | {p:.2f} | {r:.2f} | {f1:.2f} | {acc:.2f} |")
    L += ["", f"State-space verdicts that were inconclusive (search limit reached, no error found yet): {inconclusive}; "
          "they count as not detected. pm4py did not finish on "
          f"{len(rows) - len(pm_done)} models (timeout {PM4PY_TIMEOUT} s or refusal).", ""]
    agree = [r for r in pm_done if r["ours_control_flow"] in ("sound", "unsound")]
    same = sum((r["ours_control_flow"] == "sound") == r["pm4py"] for r in agree)
    L += [f"Agreement with pm4py on control flow (resources removed from both): {same} of {len(agree)} models.", ""]

    # 2. per defect class
    L += ["## Per defect class", "",
          "| Class | Models | Found by state space | Pattern reported | Pattern false alarms | Localized (structural) "
          "| Localized (diagnosis) | Auto-repaired to sound |",
          "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for c in CLASSES:
        rs = [r for r in rows if r["defect"] == c]
        others = [r for r in rows if r["defect"] != c]
        found = sum(r["verdict"] == "unsound" for r in rs)
        reported = sum(c in r["patterns"].split() for r in rs)
        false_alarm = sum(c in r["patterns"].split() for r in others)
        sl = sum(r["struct_localized"] is True for r in rs)
        dl = sum(r["diag_localized"] is True for r in rs)
        fixed = [r for r in rs if r["auto_fix"] == "yes"]
        fix_ok = sum(r["sound_after_fix"] is True for r in fixed)
        fix_txt = f"{fix_ok}/{len(fixed)}" if fixed else "manual"
        L.append(f"| {c} | {len(rs)} | {found} | {reported} | {false_alarm} | {sl} | {dl} | {fix_txt} |")
    p6 = [r for r in rows if r["defect"] == "P6" and r["good_kept"]]
    if p6:
        kept = sum(int(r["good_kept"].split("/")[0]) for r in p6)
        good = sum(int(r["good_kept"].split("/")[1]) for r in p6)
        L += ["", f"Control places on the P6 models kept {kept} of {good} good states; "
              f"all arcs weight 1 on {sum(r['unit_weights'] is True for r in p6)} of {len(p6)} models."]
    sound_rows = [r for r in rows if r["label"] == "sound"]
    L += ["", f"Pattern false alarms on the {len(sound_rows)} sound models: "
          f"{sum(r['patterns'] != '-' for r in sound_rows)}.", ""]

    # 3. running time by size
    L += ["## Running time by model size", "",
          "| Size (elements) | Models | Median states | Max states | State space, mean ± SD (ms) "
          "| Full pipeline, mean (ms) | Peak memory, mean (KB) | pm4py, mean (ms) |",
          "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, lo, hi in SIZES:
        rs = [r for r in rows if lo <= int(r["elements"]) <= hi]
        if not rs:
            continue
        st = sorted(r["states"] for r in rs)
        t = [r["time_mean_ms"] for r in rs]
        pm = [r["pm4py_ms"] for r in rs if r["pm4py_ms"] != ""]
        L.append(f"| {name} ({lo}-{hi}) | {len(rs)} | {st[len(st) // 2]} | {st[-1]} | "
                 f"{statistics.mean(t):.1f} ± {statistics.stdev(t) if len(t) > 1 else 0:.1f} | "
                 f"{statistics.mean(r['pipeline_ms'] for r in rs):.1f} | "
                 f"{statistics.mean(r['peak_kb'] for r in rs):.0f} | "
                 f"{statistics.mean(pm):.1f} |" if pm else "| - |")
    under = sum(r["time_mean_ms"] < 500 for r in rows)
    L += ["", f"State-space analysis finished within 500 ms on {under} of {len(rows)} models.", ""]
    return "\n".join(L)


def main():
    testset = Path(sys.argv[1]) if len(sys.argv) > 1 else TESTSET
    testset = testset if testset.is_absolute() else ROOT / testset
    rows = list(csv.DictReader(open(testset / "labels.csv", encoding="utf-8")))
    results = []
    with mp.Pool(1) as pool:
        for k, row in enumerate(rows, 1):
            results.append(evaluate(row, pool, testset))
            if k % 40 == 0:
                print(f"  {k}/{len(rows)} models evaluated", flush=True)
    with open(testset.parent / f"{testset.name}_results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)
    text = summary(results, testset.name)
    (testset.parent / f"{testset.name}_summary.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
