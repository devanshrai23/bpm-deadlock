"""Runs the tool on the public "BPMN for Research" collection of Camunda (models drawn in BPMN trainings).

The models are not copied into this repository: their terms allow research use only and ask that the source is
linked. Get them first, then pass the folder:

    git clone --depth 1 https://github.com/camunda/bpmn-for-research.git
    python tools/evaluate_public.py bpmn-for-research

Writes results/public_results.csv (one row per model) and results/public_summary.md. Needs pm4py for the
baseline, which is run on the single-pool models.
"""
import csv
import multiprocessing as mp
import statistics
import sys
import time
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.bpmn_parser import parse_bpmn  # noqa: E402
from src.transformer import bpmn_to_petri  # noqa: E402
from src.reachability import analyse  # noqa: E402
from src.structural import check  # noqa: E402

SOURCE = "https://github.com/camunda/bpmn-for-research"
PM4PY_TIMEOUT = 30


def _pm4py_sound(path):
    warnings.filterwarnings("ignore")
    import pm4py
    net, im, fm = pm4py.convert_to_petri_net(pm4py.read_bpmn(str(path)))
    return bool(pm4py.check_soundness(net, im, fm)[0])


def pm4py_verdict(pool, path):
    try:
        return pool.apply_async(_pm4py_sound, (path,)).get(PM4PY_TIMEOUT)
    except mp.TimeoutError:
        return "timeout"
    except Exception as err:
        return f"error: {type(err).__name__}"


def violations(r):
    return " ".join(n for n, ok in [("deadlock", not r["deadlocks"]), ("improper", not r["improper"]),
                                     ("dead-steps", not r["dead_transitions"]), ("unsafe", r["safe"])] if not ok) or "-"


def evaluate(path, base, pool):
    rel = path.relative_to(base).as_posix()
    parts = rel.split("/")
    row = {"model": rel, "language": parts[1] if len(parts) > 1 else "", "exercise": parts[2] if len(parts) > 2 else "",
           "kind": "solution" if any(k in rel for k in ("Solution", "Musterl")) else "participant"}
    try:
        model = parse_bpmn(path.read_bytes())
    except Exception as err:
        return {**row, "status": f"not read: {type(err).__name__}"}
    skipped = [w for w in model.warnings if "not supported" in w or "ignored" in w]
    net = bpmn_to_petri(model)
    t0 = time.perf_counter()
    r = analyse(net)
    ms = (time.perf_counter() - t0) * 1000
    row.update({"status": "analysed", "elements": len(model.nodes), "pools": len(model.pools),
                "message_flows": len(model.messages), "skipped_elements": len(skipped),
                "places": len(net.places), "transitions": len(net.transitions), "states": r["states"],
                "verdict": r["verdict"], "violations": violations(r), "time_ms": round(ms, 2),
                "patterns": " ".join(sorted({i["code"] for i in check(model)})) or "-",
                "implicit_split": any(len(model.outgoing(n.id)) > 1 for n in model.nodes.values()
                                      if n.kind in ("task", "start")),
                "or_gateways": sum(n.kind == "or" for n in model.nodes.values()),
                "terminate": any(n.event == "terminate" for n in model.nodes.values())})
    if len(model.pools) > 1:
        rr = analyse(bpmn_to_petri(model, strict_messages=False))
        row["verdict_relaxed"] = rr["verdict"]
    else:
        row["verdict_relaxed"] = r["verdict"]
        row["pm4py"] = pm4py_verdict(pool, path)
    return row


def share(n, d):
    return f"{n} ({100 * n / d:.1f}%)" if d else "0"


def summary(rows):
    done = [r for r in rows if r["status"] == "analysed"]
    L = ["# BPMN for Research: results", "", f"Source: {SOURCE} (research use; link kept as required).", "",
         f"Files: {len(rows)}; read and analysed: {share(len(done), len(rows))}; not read: "
         f"{len(rows) - len(done)}.", ""]
    full = [r for r in done if r["skipped_elements"] == 0]
    collab = [r for r in done if r["pools"] > 1]
    L += [f"Analysed without skipping any element: {share(len(full), len(done))}. "
          f"Collaborations (several pools): {share(len(collab), len(done))}, "
          f"{sum(r['message_flows'] > 0 for r in collab)} of them with message flows.", ""]

    L += ["## Verdicts", "", "| Group | Models | Sound | Unsound | Inconclusive | Sound, relaxed messages |",
          "| --- | --- | --- | --- | --- | --- |"]
    groups = [("All", done), ("Participants", [r for r in done if r["kind"] == "participant"]),
              ("Model solutions", [r for r in done if r["kind"] == "solution"]),
              ("Single pool", [r for r in done if r["pools"] <= 1]), ("Collaborations", collab)]
    for name, rs in groups:
        c = Counter(r["verdict"] for r in rs)
        rel = sum(r["verdict_relaxed"] == "sound" for r in rs)
        L.append(f"| {name} | {len(rs)} | {share(c['sound'], len(rs))} | {share(c['unsound'], len(rs))} | "
                 f"{share(c['inconclusive'], len(rs))} | {share(rel, len(rs))} |")
    unsound = [r for r in done if r["verdict"] == "unsound"]
    kinds = Counter(k for r in unsound for k in r["violations"].split())
    L += ["", "Problems in the unsound models (a model can have several): " +
          ", ".join(f"{k} {share(v, len(unsound))}" for k, v in kinds.most_common()) + ".", ""]

    L += ["## Structural check against the state space", ""]
    flagged = [r for r in done if r["patterns"] != "-"]
    concl = [r for r in done if r["verdict"] in ("sound", "unsound")]
    both = sum(r["patterns"] != "-" and r["verdict"] == "unsound" for r in concl)
    L += [f"Of the {sum(r['verdict'] == 'unsound' for r in concl)} unsound models, {both} have at least one pattern "
          f"(recall {both / max(1, sum(r['verdict'] == 'unsound' for r in concl)):.2f}); of the "
          f"{sum(r['patterns'] != '-' for r in concl)} models with a pattern, {both} are unsound (precision "
          f"{both / max(1, sum(r['patterns'] != '-' for r in concl)):.2f}).", "",
          "Patterns found: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(
              p for r in flagged for p in r["patterns"].split()).items())) + ".", ""]

    pm = [r for r in done if r.get("pm4py") in (True, False) and r["verdict"] in ("sound", "unsound")]
    agree = sum((r["verdict"] == "sound") == r["pm4py"] for r in pm)
    L += ["## Agreement with pm4py (single-pool models)", "",
          f"pm4py gave a verdict on {len([r for r in done if r.get('pm4py') in (True, False)])} of "
          f"{len([r for r in done if r['pools'] <= 1])} single-pool models; where both tools gave one, they agree on "
          f"{share(agree, len(pm))}.", ""]
    dis = [r for r in pm if (r["verdict"] == "sound") != r["pm4py"]]
    if dis:
        split = [r for r in dis if r["implicit_split"]]
        rest = [r for r in dis if not r["implicit_split"]]
        L += [f"Of the {len(dis)} disagreements, {len(split)} are in models where a task or start event has several "
              "outgoing flows, which BPMN defines as a parallel split and pm4py's importer reads as a choice. Of the "
              f"other {len(rest)}: {sum(r['or_gateways'] > 0 for r in rest)} contain OR-gateways, "
              f"{sum(r['terminate'] for r in rest)} terminate events; ours unsound and pm4py sound in "
              f"{sum(r['verdict'] == 'unsound' for r in rest)}.", ""]

    t = sorted(r["time_ms"] for r in done)
    st = sorted(r["states"] for r in done)
    L += ["## Running time", "",
          f"States: median {st[len(st) // 2]}, 95th percentile {st[int(0.95 * (len(st) - 1))]}, maximum {st[-1]}. "
          f"State-space analysis: median {statistics.median(t):.1f} ms, 95th percentile "
          f"{t[int(0.95 * (len(t) - 1))]:.1f} ms, maximum {t[-1]:.0f} ms; within 500 ms on "
          f"{share(sum(x < 500 for x in t), len(t))}.", ""]
    return "\n".join(L)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    base = Path(sys.argv[1]).resolve()
    files = sorted(base.rglob("*.bpmn"))
    rows = []
    with mp.Pool(1) as pool:
        for k, path in enumerate(files, 1):
            rows.append(evaluate(path, base, pool))
            if k % 250 == 0:
                print(f"  {k}/{len(files)}", flush=True)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with open(ROOT / "results" / "public_results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    text = summary(rows)
    (ROOT / "results" / "public_summary.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
