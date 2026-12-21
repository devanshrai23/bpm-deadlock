def _forward(model, start_flow, stop_nodes):
    seen, stack = set(), [start_flow]
    while stack:
        fid = stack.pop()
        if fid in seen:
            continue
        seen.add(fid)
        tgt = model.flows[fid].tgt
        if tgt in stop_nodes:
            continue
        stack.extend(f.id for f in model.outgoing(tgt))
    return seen


def _split_join_mismatch(model, split_kinds, join_kind, code, severity, title, explain, fix):
    issues = []
    joins = [n for n in model.nodes.values() if n.kind == join_kind and len(model.incoming(n.id)) > 1]
    splits = [n for n in model.nodes.values() if n.kind in split_kinds and len(model.outgoing(n.id)) > 1]
    for x in splits:
        branches = model.outgoing(x.id)
        for j in joins:
            inc = [f.id for f in model.incoming(j.id)]
            reach = {b.id: _forward(model, b.id, {j.id, x.id}) for b in branches}
            hit = False
            for a in inc:
                for b in inc:
                    if a == b:
                        continue
                    # one branch of x reaches a but not b, another reaches b but not a
                    if any(a in reach[k1] and b not in reach[k1] for k1 in reach) and \
                       any(b in reach[k2] and a not in reach[k2] for k2 in reach):
                        hit = True
            if hit:
                issues.append({"code": code, "severity": severity, "title": title,
                               "nodes": [x.id, j.id],
                               "message": explain.format(split=model.label(x.id), join=model.label(j.id)),
                               "fix": fix.format(split=model.label(x.id), join=model.label(j.id)),
                               "auto_fix": {"node": j.id, "new_kind": "xor" if join_kind == "and" else "and"}})
    return issues


def _dominators(model):
    """dom[n] = the nodes every path from a start event to n passes through (n included)."""
    starts = [n.id for n in model.nodes.values() if n.kind == "start"]
    seen, stack = set(starts), list(starts)
    while stack:
        for f in model.outgoing(stack.pop()):
            if f.tgt not in seen:
                seen.add(f.tgt)
                stack.append(f.tgt)
    dom = {n: ({n} if n in starts else set(seen)) for n in seen}
    changed = True
    while changed:
        changed = False
        for n in seen:
            if n in starts:
                continue
            preds = [f.src for f in model.incoming(n) if f.src in seen]
            new = {n} | set.intersection(*(dom[p] for p in preds)) if preds else {n}
            if new != dom[n]:
                dom[n], changed = new, True
    return dom


def _and_join_loops(model):
    """P2: an AND-join that is the entry of a loop, i.e. one of its incoming flows is a back edge.

    A flow s -> j is a back edge when j dominates s: s can only be reached through j. An AND block
    that merely lies inside a loop has no such flow, so it is not reported.
    """
    issues = []
    dom = _dominators(model)
    for j in model.nodes.values():
        if j.kind != "and" or len(model.incoming(j.id)) < 2:
            continue
        for f in model.incoming(j.id):
            if j.id in dom.get(f.src, ()):
                issues.append({"code": "P2", "severity": "deadlock", "title": "AND-join at a loop entry",
                               "nodes": [j.id],
                               "message": f"'{model.label(j.id)}' waits for the loop-back flow "
                                          f"'{f.name or f.id}', which can only arrive after the join itself has fired.",
                               "fix": f"Use an XOR-join (merge) at '{model.label(j.id)}'.",
                               "auto_fix": {"node": j.id, "new_kind": "xor"}})
                break
    return issues


def _dead_ends(model):
    return [{"code": "P4", "severity": "deadlock", "title": "Dead end (no outgoing flow)",
             "nodes": [n.id],
             "message": f"'{model.label(n.id)}' has no outgoing flow, so its token never reaches the end. "
                        "Any join waiting for this path waits for ever.",
             "fix": "Add a recovery path (e.g. resubmission loop) or route it to a coordinated rejection.",
             "auto_fix": None}
            for n in model.nodes.values() if n.kind != "end" and not model.outgoing(n.id)]


def _unreachable(model):
    starts = [n.id for n in model.nodes.values() if n.kind == "start"]
    seen, stack = set(starts), list(starts)
    boundary = {}
    for n in model.nodes.values():
        if n.kind == "boundary":
            boundary.setdefault(n.attached_to, []).append(n.id)
    while stack:
        nid = stack.pop()
        for nxt in [f.tgt for f in model.outgoing(nid)] + boundary.get(nid, []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return [{"code": "P5", "severity": "warning", "title": "Unreachable element", "nodes": [n.id],
             "message": f"'{model.label(n.id)}' cannot be reached from the start event.",
             "fix": "Connect it to the flow or delete it.", "auto_fix": None}
            for n in model.nodes.values() if n.id not in seen]


def _resource_order(model):
    def res(n, k):
        return [r.strip() for r in n.doc.get(k, "").split(",") if r.strip()]

    order = {}   # (held, taken) -> node id where it happens
    starts = [n.id for n in model.nodes.values() if n.kind == "start"]
    stack = [(s, frozenset()) for s in starts]
    seen = set()
    while stack:
        nid, held = stack.pop()
        if (nid, held) in seen:
            continue
        seen.add((nid, held))
        n = model.nodes[nid]
        # a task takes all the resources it lists in one step, so it only orders them
        # after the resources held before it, never against each other
        taken = res(n, "acquire")
        for r in taken:
            for h in held - set(taken):
                order.setdefault((h, r), nid)
        held = held | set(taken)
        held = held - set(res(n, "release"))
        for f in model.outgoing(nid):
            stack.append((f.tgt, held))
    issues, done = [], set()
    for (a, b), where in order.items():
        if (b, a) in order and frozenset((a, b)) not in done:
            done.add(frozenset((a, b)))
            other = order[(b, a)]
            issues.append({"code": "P6", "severity": "deadlock", "title": "Resources taken in opposite order",
                           "nodes": [where, other],
                           "message": f"One path holds '{a}' and then requests '{b}' (at '{model.label(where)}'), "
                                      f"another holds '{b}' and then requests '{a}' (at '{model.label(other)}'). "
                                      "If both run together each waits for the other (circular wait).",
                           "fix": f"Take '{a}' and '{b}' in the same order on every path, or add a "
                                  "siphon control place (see Fix step).",
                           "auto_fix": None})
    return issues


def check(model):
    issues = []
    issues += _split_join_mismatch(
        model, ("xor", "or", "event"), "and", "P1", "deadlock", "XOR-split closed by AND-join",
        "'{split}' starts only ONE of its branches, but '{join}' waits for ALL of them.",
        "Replace '{join}' by an XOR-join (merge).")
    issues += _and_join_loops(model)
    issues += _split_join_mismatch(
        model, ("and",), "xor", "P3", "improper completion", "AND-split closed by XOR-join",
        "'{split}' starts ALL its branches, but '{join}' lets each one through on its own, "
        "so the rest of the process runs more than once.",
        "Replace '{join}' by an AND-join (synchronise).")
    issues += _dead_ends(model)
    issues += _unreachable(model)
    issues += _resource_order(model)
    return issues
