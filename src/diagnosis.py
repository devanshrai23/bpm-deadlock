from .reachability import marking_text

def unsafe_origins(net, unsafe_flows):
    """Transitions that put a second token on a flow although none of their own inputs ever holds two:
    where a missing synchronisation starts (e.g. an XOR-join merging parallel branches)."""
    unsafe = set(unsafe_flows)
    found = []
    seen = set()
    for p in sorted(unsafe):
        for t in net.preset_of_place(p):
            key = (p, net.transitions[t].bpmn_id)       # one line per BPMN element, not per transition
            if not any(q in unsafe for q in net.pre[t]) and key not in seen:
                seen.add(key)
                found.append((p, t))
    return found


def explain(net, dead, unsafe_flows=()):
    m = dead["marking"]
    waiting = []
    for p, t in unsafe_origins(net, unsafe_flows):
        waiting.append({"place": p, "transition": t, "missing": [],
                        "text": f"'{net.transitions[t].label}' can put a second token on '{net.places[p].label}', "
                                "so the steps after it can run twice (missing synchronisation)."})
    for p, n in m.items():
        if not n or net.places[p].kind in ("resource", "sink"):
            continue
        consumers = net.postset_of_place(p)
        if not consumers:
            waiting.append({"place": p, "transition": None, "missing": [],
                            "text": f"Token in '{net.places[p].label}' but no transition ever takes it "
                                    "(dead end)."})
        for t in consumers:
            missing = [q for q, w in net.pre[t].items() if m.get(q, 0) < w]
            if missing:
                names = ", ".join(f"'{net.places[q].label}'" for q in missing)
                waiting.append({"place": p, "transition": t, "missing": missing,
                                "text": f"'{net.transitions[t].label}' has a token in "
                                        f"'{net.places[p].label}' but is still waiting for {names}."})
    bpmn_nodes = sorted({net.transitions[w["transition"]].bpmn_id for w in waiting if w["transition"]})
    trace = [net.transitions[t].label for t in dead["trace"]]
    return {
        "kind": dead["kind"],
        "tokens": marking_text(net, m),
        "waiting": waiting,
        "bpmn_nodes": bpmn_nodes,
        "trace": trace,
        "highlight_places": [w["place"] for w in waiting] + [q for w in waiting for q in w["missing"]],
        "highlight_transitions": [w["transition"] for w in waiting if w["transition"]],
    }
