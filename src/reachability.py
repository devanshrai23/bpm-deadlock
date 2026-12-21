from collections import deque
from dataclasses import dataclass, field
import time

MAX_STATES = 20000
UNBOUNDED_LIMIT = 50   # tokens in one place above this -> treat as unbounded

def key(m):
    """A marking as a hashable, sorted tuple (zero places left out)."""
    return tuple(sorted((p, n) for p, n in m.items() if n))


@dataclass
class ReachabilityGraph:
    markings: list = field(default_factory=list)   # index -> marking dict
    edges: list = field(default_factory=list)      # (from_idx, transition_id, to_idx)
    parent: dict = field(default_factory=dict)     # idx -> (prev_idx, transition_id)
    truncated: bool = False
    unbounded: bool = False
    cut: set = field(default_factory=set)          # states whose successors were not explored

    def succ(self):
        s = {i: [] for i in range(len(self.markings))}
        for a, t, b in self.edges:
            s[a].append((t, b))
        return s

    def trace_to(self, idx):
        """Firing sequence (list of transition ids) from M0 to marking idx."""
        seq = []
        while idx in self.parent:
            idx, t = self.parent[idx]
            seq.append(t)
        return list(reversed(seq))


def build_graph(net, max_states=MAX_STATES):
    rg = ReachabilityGraph()
    index = {}
    m0 = {p: n for p, n in net.m0.items() if n}
    rg.markings.append(m0)
    index[key(m0)] = 0
    queue = deque([0])
    while queue:
        i = queue.popleft()
        m = rg.markings[i]
        for t in net.enabled(m):
            m2 = net.fire(t, m)
            k = key(m2)
            if k not in index:
                if len(rg.markings) >= max_states:
                    rg.truncated = True
                    rg.cut.add(i)
                    continue
                if any(n > UNBOUNDED_LIMIT for n in m2.values()):
                    rg.unbounded = True
                    rg.cut.add(i)
                    continue
                index[k] = len(rg.markings)
                rg.markings.append(m2)
                rg.parent[index[k]] = (i, t)
                queue.append(index[k])
            rg.edges.append((i, t, index[k]))
    return rg


def classify(net, m):
    if net.is_final(m):
        return "final"
    ends = getattr(net, "end_places", None)
    if not ends and getattr(net, "cases", 1) > 1:   # several cases: any case still holding work is stuck
        stuck = any(n and net.places[p].kind not in ("sink", "resource", "monitor") for p, n in m.items())
        return "deadlock" if stuck else "improper completion"
    if not ends:
        return "improper completion" if net.ended(m) else "deadlock"
    # collaboration: a pool still holding work is stuck (deadlock); if only end tokens and unreceived
    # messages remain, every started pool has finished but not cleanly (improper completion)
    stuck = any(n and p not in ends and net.places[p].kind not in ("message", "resource", "monitor")
                for p, n in m.items())
    return "deadlock" if stuck or not net.ended(m) else "improper completion"


def analyse(net, max_states=MAX_STATES):
    """Run the full reachability analysis and return a result dict."""
    t0 = time.perf_counter()
    rg = build_graph(net, max_states)
    succ = rg.succ()

    dead = [i for i, out in succ.items() if not out and i not in rg.cut]
    problems = []
    for i in dead:
        kind = classify(net, rg.markings[i])
        if kind != "final":
            problems.append({"index": i, "kind": kind, "marking": rg.markings[i],
                             "trace": rg.trace_to(i)})

    # option to complete: reverse search from the final marking
    finals = [i for i, m in enumerate(rg.markings) if net.is_final(m)]
    can_finish = set(finals)
    rev = {i: [] for i in range(len(rg.markings))}
    for a, _, b in rg.edges:
        rev[b].append(a)
    q = deque(finals)
    while q:
        b = q.popleft()
        for a in rev[b]:
            if a not in can_finish:
                can_finish.add(a)
                q.append(a)
    dead_set = set(dead)
    livelocks = [i for i in range(len(rg.markings)) if i not in can_finish and i not in dead_set]

    proper = not any(net.improper(m) for m in rg.markings) and \
        not any(p["kind"] == "improper completion" for p in problems)
    fired = {t for _, t, _ in rg.edges}
    dead_transitions = [t for t in net.transitions if t not in fired]

    option_to_complete = len(can_finish) == len(rg.markings) and not rg.truncated
    sound = option_to_complete and proper and not dead_transitions and not rg.unbounded
    unsafe_flows = sorted({p for m in rg.markings for p, n in m.items()
                           if n > 1 and net.places[p].kind == "flow"}) if getattr(net, "cases", 1) == 1 else []
    # A dead marking or an improper completion found in the explored part is a definite
    # violation. Without one, a search cut short by a limit proves nothing either way.
    if problems or not proper:
        verdict = "unsound"
    elif rg.truncated or rg.unbounded:
        verdict = "inconclusive"
    else:
        verdict = "sound" if sound else "unsound"
    return {
        "graph": rg,
        "states": len(rg.markings),
        "edges": len(rg.edges),
        "dead_markings": problems,
        "deadlocks": [p for p in problems if p["kind"] == "deadlock"],
        "improper": [p for p in problems if p["kind"] == "improper completion"],
        "livelock_states": livelocks,
        "option_to_complete": option_to_complete,
        "proper_completion": proper,
        "dead_transitions": dead_transitions,
        "final_reachable": bool(finals),
        "sound": sound,
        "verdict": verdict,
        "safe": not unsafe_flows,
        "unsafe_flows": unsafe_flows,
        "truncated": rg.truncated,
        "unbounded": rg.unbounded,
        "time_ms": (time.perf_counter() - t0) * 1000,
    }


def marking_text(net, m):
    return ", ".join(f"{net.places[p].label}" + (f" ×{n}" if n > 1 else "")
                     for p, n in sorted(m.items()) if n) or "(empty)"
