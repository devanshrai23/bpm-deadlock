"""Generates a labelled test set of BPMN models: sound models and models with one injected defect.

Sound models are built from nested blocks (sequence, XOR block, AND block, loop), so they are sound by
construction. Each faulty model gets exactly one defect from one of the classes P1-P6, and records the
BPMN elements the defect was injected into.

    python tools/generate_testset.py                                   # test set: seed 2027, results/testset
    python tools/generate_testset.py --seed 2026 --out results/testset_dev   # development set
"""
import argparse
import csv
import random
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "testset"
SEED = 2027                # the development set used seed 2026
PER_DEFECT = 20            # faulty models per defect class
SOUND = 120                # sound models (balanced against the 6 x 20 faulty ones)
SIZE_RANGE = (20, 150)     # target number of BPMN elements
MAX_AND = 30               # largest AND block; AND blocks are not nested, as in most real models
DEFECTS = ["P1", "P2", "P3", "P4", "P5", "P6"]
TAG = {"start": "startEvent", "end": "endEvent", "task": "task", "xor": "exclusiveGateway",
       "and": "parallelGateway"}


class Model:
    def __init__(self):
        self.nodes = {}        # id -> dict(kind, name, doc)
        self.flows = []        # [id, src, tgt]
        self.blocks = {"xor": [], "and": [], "loop": []}   # (split, join) of each block
        self.branch_ends = []  # (last task of a branch, join it flows into)
        self.resource_tasks = None
        self._n = 0

    def node(self, kind, name="", doc=""):
        self._n += 1
        nid = f"n{self._n}"
        self.nodes[nid] = {"kind": kind, "name": name, "doc": doc}
        return nid

    def flow(self, src, tgt):
        self.flows.append([f"f{len(self.flows) + 1}", src, tgt])

    def size(self):
        return len(self.nodes)


def split_budget(rng, budget, parts):
    """Split budget into `parts` positive integers."""
    cuts = sorted(rng.sample(range(1, budget), parts - 1)) if budget > parts else list(range(1, parts))
    sizes = [b - a for a, b in zip([0] + cuts, cuts + [budget])]
    return [max(1, s) for s in sizes]


def block(m, rng, budget, depth=0, in_and=False):
    """Emit a block of about `budget` elements; return (first, last) element ids."""
    if budget <= 2 or depth > 6:
        t = m.node("task", f"Task {m._n + 1}")
        return t, t
    can_and = not in_and and budget <= MAX_AND
    choice = rng.choices(["seq", "xor", "and", "loop"], weights=[4, 3, 2 if can_and else 0, 1])[0]
    if choice == "seq" or budget < 5:
        parts = split_budget(rng, budget, min(rng.randint(2, 4), budget))
        ends = [block(m, rng, b, depth + 1, in_and) for b in parts]
        for (_, a), (b, _) in zip(ends, ends[1:]):
            m.flow(a, b)
        return ends[0][0], ends[-1][1]
    if choice == "loop":
        merge, split = m.node("xor", "Loop entry"), m.node("xor", "Repeat?")
        first, last = block(m, rng, budget - 2, depth + 1, in_and)
        m.flow(merge, first)
        m.flow(last, split)
        m.flow(split, merge)                     # back edge; the exit flow is added by the caller
        m.blocks["loop"].append((split, merge))
        return merge, split
    k = rng.choice([2, 2, 3]) if choice == "and" else rng.choice([2, 3])
    split, join = m.node(choice, f"{choice.upper()}-split"), m.node(choice, f"{choice.upper()}-join")
    for b in split_budget(rng, budget - 2, k):
        first, last = block(m, rng, b, depth + 1, in_and or choice == "and")
        m.flow(split, first)
        m.flow(last, join)
        if m.nodes[last]["kind"] == "task":
            m.branch_ends.append((last, join))
    m.blocks[choice].append((split, join))
    return split, join


def resource_block(m, reverse):
    """Two parallel branches that both take resources r1 and r2; `reverse` swaps the order in one branch."""
    split, join = m.node("and", "AND-split"), m.node("and", "AND-join")
    tasks = []
    for b, order in enumerate([("r1", "r2"), ("r2", "r1") if reverse else ("r1", "r2")]):
        a1 = m.node("task", f"Take {order[0]} (branch {b + 1})", f"acquire: {order[0]}")
        a2 = m.node("task", f"Take {order[1]} (branch {b + 1})", f"acquire: {order[1]}")
        rel = m.node("task", f"Work and release (branch {b + 1})", "release: r1, r2")
        m.flow(split, a1)
        m.flow(a1, a2)
        m.flow(a2, rel)
        m.flow(rel, join)
        tasks += [a1, a2]
    m.resource_tasks = tasks
    return split, join


def build(rng, target, with_resources, reverse=False):
    m = Model()
    start, end = m.node("start", "Start"), m.node("end", "End")
    budget = target - 2 - (8 if with_resources else 0)
    first, last = block(m, rng, max(budget, 3))
    m.flow(start, first)
    if with_resources:
        rs, rj = resource_block(m, reverse)
        m.flow(last, rs)
        last = rj
    m.flow(last, end)
    return m


def inject(m, defect, rng):
    """Apply one defect in place; return the ids of the elements it was injected into, or None if impossible."""
    if defect == "P1" and m.blocks["xor"]:
        _, join = rng.choice(m.blocks["xor"])
        m.nodes[join]["kind"] = "and"
        return [join]
    if defect == "P2" and m.blocks["loop"]:
        _, merge = rng.choice(m.blocks["loop"])
        m.nodes[merge]["kind"] = "and"
        return [merge]
    if defect == "P3" and m.blocks["and"]:
        _, join = rng.choice(m.blocks["and"])
        m.nodes[join]["kind"] = "xor"
        return [join]
    if defect == "P4" and m.branch_ends:
        task, join = rng.choice(m.branch_ends)
        m.flows = [f for f in m.flows if not (f[1] == task and f[2] == join)]
        return [task]
    if defect == "P5" and (m.blocks["xor"] or m.blocks["loop"]):
        merge = rng.choice([j for _, j in m.blocks["xor"]] + [j for _, j in m.blocks["loop"]])
        t = m.node("task", "Unreachable task")
        m.flow(t, merge)
        return [t]
    if defect == "P6":
        return list(m.resource_tasks or []) or None
    return None


def to_xml(m, key, resources):
    out = {i: [] for i in m.nodes}
    inc = {i: [] for i in m.nodes}
    for fid, s, t in m.flows:
        out[s].append(fid)
        inc[t].append(fid)
    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
         f'id="Defs_{key}" targetNamespace="http://bpmn.io/schema/bpmn">',
         f'  <bpmn:process id="Process_{key}" name="{key}" isExecutable="false">']
    if resources:
        L.append('    <bpmn:documentation>resources: r1=1, r2=1</bpmn:documentation>')
    for nid, n in m.nodes.items():
        L.append(f'    <bpmn:{TAG[n["kind"]]} id="{nid}" name="{escape(n["name"])}">')
        if n["doc"]:
            L.append(f'      <bpmn:documentation>{escape(n["doc"])}</bpmn:documentation>')
        L += [f'      <bpmn:incoming>{f}</bpmn:incoming>' for f in inc[nid]]
        L += [f'      <bpmn:outgoing>{f}</bpmn:outgoing>' for f in out[nid]]
        L.append(f'    </bpmn:{TAG[n["kind"]]}>')
    L += [f'    <bpmn:sequenceFlow id="{fid}" sourceRef="{s}" targetRef="{t}" />' for fid, s, t in m.flows]
    L += ['  </bpmn:process>', '</bpmn:definitions>', '']
    return "\n".join(L)


def generate(out=OUT, seed=SEED, sound=SOUND, per_defect=PER_DEFECT):
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.bpmn"):
        old.unlink()
    plan = [("sound", None)] * sound + [(d, d) for d in DEFECTS for _ in range(per_defect)]
    rows = []
    for k, (label, defect) in enumerate(plan, 1):
        while True:   # retry until the generated model has the structure the defect needs
            target = rng.randint(SIZE_RANGE[0], SIZE_RANGE[1] + 30)
            with_res = defect == "P6" or (defect is None and rng.random() < 1 / 3)
            m = build(rng, target, with_res, reverse=(defect == "P6"))
            injected = inject(m, defect, rng) if defect else []
            if injected is not None and SIZE_RANGE[0] <= m.size() <= SIZE_RANGE[1]:
                break
        key = f"T{k:03d}_{label}"
        (out / f"{key}.bpmn").write_text(to_xml(m, key, with_res), encoding="utf-8")
        rows.append({"model": key, "label": "sound" if defect is None else "faulty",
                     "defect": defect or "-", "injected_into": " ".join(injected),
                     "elements": m.size(), "resources": "yes" if with_res else "no"})
    with open(out / "labels.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    out = args.out if args.out.is_absolute() else ROOT / args.out
    rows = generate(out=out, seed=args.seed)
    sizes = [r["elements"] for r in rows]
    print(f"{len(rows)} models written to {out} ({min(sizes)}-{max(sizes)} elements, seed {args.seed})")
    sys.exit(0)
