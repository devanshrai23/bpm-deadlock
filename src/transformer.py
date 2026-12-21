from itertools import combinations
from .petri_net import PetriNet
from .bpmn_parser import branch_probabilities


def _flow_place(net, model, f):
    label = f"{model.label(f.src)} → {model.label(f.tgt)}" + (f" [{f.name}]" if f.name else "")
    return net.add_place("p_" + f.id, label, "flow")


def _or_pairs(model):
    """Match each OR-join with the OR-split that opens it: every branch of the split reaches exactly one
    incoming flow of the join, and every incoming flow is reached by one branch. Returns
    {join: (split, {branch index: incoming flow id})}. Unmatched OR-joins are left out."""
    from .structural import _forward
    pairs = {}
    joins = [n for n in model.nodes.values() if n.kind == "or" and len(model.incoming(n.id)) > 1]
    splits = [n for n in model.nodes.values() if n.kind == "or" and len(model.outgoing(n.id)) > 1]
    for j in joins:
        inc = {f.id for f in model.incoming(j.id)}
        for s in splits:
            mapping = {}
            for k, b in enumerate(model.outgoing(s.id)):
                hit = _forward(model, b.id, {j.id, s.id}) & inc
                if len(hit) != 1:
                    break
                mapping[k] = hit.pop()
            else:
                if sorted(mapping.values()) == sorted(inc):
                    pairs[j.id] = (s.id, mapping)
                    break
    return pairs


def _resources_of(node, key):
    return [r.strip() for r in node.doc.get(key, "").split(",") if r.strip()]


def bpmn_to_petri(model, strict_messages=True):
    """Map a BPMN model to a workflow net.

    strict_messages: a collaboration has ended properly only when every message sent was also received.
    With False, messages nobody received may be left over at the end, as in Kraeuter et al.
    """
    collab = len(model.pools) > 1      # several pools: each gets its own start and end place
    net = PetriNet(model.name)
    net.add_place("i", "start (source)", "source")
    if not collab:
        net.add_place("o", "end (sink)", "sink")
    for r in model.resources:
        net.add_place("r_" + r, f"{r} (free)", "resource")
    owner = {}                         # place -> pool, for terminate end events

    def place(pid, label, kind, pool):
        owner[pid] = pool
        return net.add_place(pid, label, kind)

    # event-based gateway: all its outgoing flows share one place, so the first event to happen wins
    shared = {}
    for n in model.nodes.values():
        if n.kind == "event" and model.outgoing(n.id):
            eb = place("eb_" + n.id, f"after '{model.label(n.id)}' (first event wins)", "internal", n.pool)
            for f in model.outgoing(n.id):
                shared[f.id] = eb
    fp = {}
    for f in model.flows.values():
        fp[f.id] = shared.get(f.id) or _flow_place(net, model, f)
        owner[fp[f.id]] = model.nodes[f.src].pool

    def begin(pool):
        return place("start_" + pool, f"{model.pools[pool]} started", "internal", pool) if collab else "i"

    def finish(pool):
        return place("end_" + pool, f"{model.pools[pool]} finished", "sink", pool) if collab else "o"

    # a message start event with an incoming message flow creates its pool when the message arrives
    triggered = {mf.tgt for mf in model.messages.values()}

    or_pairs = _or_pairs(model)
    or_marker = {}  # (OR-split, branch subset) -> place remembering which branches it started
    for j, (s, mapping) in or_pairs.items():
        k = len(model.outgoing(s))
        for size in range(1, k + 1):
            for combo in combinations(range(k), size):
                or_marker[(s, combo)] = place(f"or_{s}_{'_'.join(map(str, combo))}",
                                              f"'{model.label(s)}' started branches {'+'.join(map(str, combo))}",
                                              "internal", model.nodes[s].pool)
    for n in model.nodes.values():
        if n.kind == "or" and len(model.incoming(n.id)) > 1 and n.id not in or_pairs:
            model.warnings.append(f"OR-join '{model.label(n.id)}' has no matching OR-split; "
                                  "it is approximated as an XOR-join.")
    main = {}       # BPMN element -> transitions that perform it (they send and receive its messages)
    sends_at = {}   # a task that both sends and receives: its first step sends, its last step receives
    senders = {mf.src for mf in model.messages.values()}
    receivers = {mf.tgt for mf in model.messages.values()}
    task_src = {}   # activity -> its input places (a boundary event competes for them)
    terminating = []
    for n in model.nodes.values():
        if n.kind == "boundary":
            continue
        ins = list(dict.fromkeys(fp[f.id] for f in model.incoming(n.id)))
        outs_flows = model.outgoing(n.id)
        outs = list(dict.fromkeys(fp[f.id] for f in outs_flows))
        label = model.label(n.id)

        if n.kind == "start":
            t = net.add_transition("t_" + n.id, label, bpmn_id=n.id, silent=True)
            if not (collab and n.id in triggered):
                net.arc_in(begin(n.pool), t)
            for p in outs:
                net.arc_out(t, p)
            main[n.id] = [t]
            continue

        # a node with no incoming flow (and not a start event) can never run: its input place is never
        # marked. Without this place its transition would have no input at all and could fire forever.
        if not ins:
            ins = [place("unreached_" + n.id, f"before '{label}' (no incoming flow)", "stuck", n.pool)]

        if n.kind == "end":
            main[n.id] = []
            for k, p in enumerate(ins):
                t = net.add_transition(f"t_{n.id}" + (f"_{k}" if len(ins) > 1 else ""), label,
                                       bpmn_id=n.id, silent=True)
                net.arc_in(p, t)
                net.arc_out(t, finish(n.pool))
                main[n.id].append(t)
                if n.event == "terminate":
                    terminating.append((t, n.pool))
            continue

        # a node with no outgoing flow (and not an end event) is a dead end:
        # its token goes into a "stuck" place that nothing ever consumes.
        if not outs:
            outs = [place("stuck_" + n.id, f"after '{label}' (no outgoing flow)", "stuck", n.pool)]

        if n.kind == "task":
            src = ins
            if len(ins) > 1:   # several incoming flows into a task = implicit XOR-merge
                m = place("m_" + n.id, f"before '{label}'", "internal", n.pool)
                for k, p in enumerate(ins):
                    tm = net.add_transition(f"t_{n.id}_merge{k}", f"merge into {label}", bpmn_id=n.id, silent=True)
                    net.arc_in(p, tm)
                    net.arc_out(tm, m)
                src = [m]
            if n.id in senders and n.id in receivers:
                # a conversation inside one activity: it sends at its start and receives before it ends
                busy = place("busy_" + n.id, f"during '{label}'", "internal", n.pool)
                ts = net.add_transition(f"t_{n.id}_start", f"{label} (start)", bpmn_id=n.id)
                for p in src:
                    net.arc_in(p, ts)
                net.arc_out(ts, busy)
                sends_at[n.id] = [ts]
                src = [busy]
            t = net.add_transition("t_" + n.id, label, bpmn_id=n.id, time=float(n.doc.get("time", 0)))
            for p in src:
                net.arc_in(p, t)
            for p in outs:
                net.arc_out(t, p)
            for r in _resources_of(n, "acquire") + _resources_of(n, "uses"):
                net.add_place("r_" + r, f"{r} (free)", "resource")
                net.arc_in("r_" + r, t)
            for r in _resources_of(n, "release") + _resources_of(n, "uses"):
                net.add_place("r_" + r, f"{r} (free)", "resource")
                net.arc_out(t, "r_" + r)
            main[n.id], task_src[n.id] = [t], src
            continue

        if n.kind == "and":
            t = net.add_transition("t_" + n.id, label, bpmn_id=n.id, silent=True)
            for p in ins:
                net.arc_in(p, t)
            for p in outs:
                net.arc_out(t, p)
            continue

        if n.kind == "event":   # one transition per incoming flow, each into the shared place
            for k, p in enumerate(ins):
                t = net.add_transition(f"t_{n.id}" + (f"_in{k}" if len(ins) > 1 else ""), label,
                                       bpmn_id=n.id, silent=True)
                net.arc_in(p, t)
                for q in outs:
                    net.arc_out(t, q)
            continue

        if n.id in or_pairs:   # OR-join: wait for exactly the branches its OR-split started
            s, mapping = or_pairs[n.id]
            for (split, combo), marker in or_marker.items():
                if split != s:
                    continue
                t = net.add_transition(f"t_{n.id}_or{'_'.join(map(str, combo))}", f"{label} (sync)",
                                       bpmn_id=n.id, silent=True)
                net.arc_in(marker, t)
                for c in combo:
                    net.arc_in(fp[mapping[c]], t)
                for q in outs:
                    net.arc_out(t, q)
            continue

        # XOR / OR gateway
        src = ins
        if len(ins) > 1 and len(outs) > 1:   # mixed gateway: merge first, then split
            m = place("m_" + n.id, f"inside '{label}'", "internal", n.pool)
            for k, p in enumerate(ins):
                tj = net.add_transition(f"t_{n.id}_in{k}", f"{label} (merge)", bpmn_id=n.id, silent=True)
                net.arc_in(p, tj)
                net.arc_out(tj, m)
            src = [m]
        if len(src) > 1:                     # pure join: one transition per incoming branch
            for k, p in enumerate(src):
                tj = net.add_transition(f"t_{n.id}_in{k}", f"{label} (merge)", bpmn_id=n.id, silent=True)
                net.arc_in(p, tj)
                for q in outs:
                    net.arc_out(tj, q)
            continue
        if n.kind == "or" and len(outs) > 1:  # OR split: any non-empty subset of branches
            for size in range(1, len(outs) + 1):
                for combo in combinations(range(len(outs)), size):
                    names = "+".join(outs_flows[c].name or outs_flows[c].id for c in combo)
                    t = net.add_transition(f"t_{n.id}_or{'_'.join(map(str, combo))}", f"{label}: {names}",
                                           bpmn_id=n.id, silent=True)
                    for p in src:
                        net.arc_in(p, t)
                    for c in combo:
                        net.arc_out(t, outs[c])
                    if (n.id, combo) in or_marker:
                        net.arc_out(t, or_marker[(n.id, combo)])
            continue
        # XOR split (or a gateway with one in / one out)
        probs = branch_probabilities(model, n.id)[0]
        for k, p_out in enumerate(outs):
            fl = outs_flows[k] if k < len(outs_flows) else None
            branch = (fl.name or fl.id) if fl else "stuck"
            t = net.add_transition(f"t_{n.id}_out{k}", f"{label}: {branch}" if len(outs) > 1 else label,
                                   bpmn_id=n.id, silent=True,
                                   prob=probs[fl.id] if fl else 1.0)
            for p in src:
                net.arc_in(p, t)
            net.arc_out(t, p_out)

    # interrupting boundary event: instead of the activity it sits on, take the boundary path
    for n in model.nodes.values():
        if n.kind != "boundary":
            continue
        label = model.label(n.id)
        src = task_src.get(n.attached_to) or [place("unreached_" + n.id, f"before '{label}' (not attached)",
                                                     "stuck", n.pool)]
        outs = list(dict.fromkeys(fp[f.id] for f in model.outgoing(n.id))) or \
            [place("stuck_" + n.id, f"after '{label}' (no outgoing flow)", "stuck", n.pool)]
        attached = model.label(n.attached_to) if n.attached_to in model.nodes else n.attached_to
        t = net.add_transition("t_" + n.id, f"{label} (on '{attached}')", bpmn_id=n.id)
        for p in src:
            net.arc_in(p, t)
        for p in outs:
            net.arc_out(t, p)
        main[n.id] = [t]

    # message flow: a buffer place filled by the sender and emptied by the receiver. Several message flows
    # into one receiver share its inbox: a message from any of the senders triggers it.
    net.message_places = {}
    by_target = {}
    for mf in model.messages.values():
        by_target.setdefault(mf.tgt, []).append(mf)
    for tgt, mfs in by_target.items():
        if len(mfs) == 1:
            mf = mfs[0]
            label = f"message{' ' + repr(mf.name) if mf.name else ''}: {model.label(mf.src)} → {model.label(tgt)}"
            pm = net.add_place("msg_" + mf.id, label, "message")
        else:
            pm = net.add_place("inbox_" + tgt, f"messages for {model.label(tgt)}", "message")
        for t in main.get(tgt, []):
            net.arc_in(pm, t)
        for mf in mfs:
            net.message_places[mf.id] = pm
            for t in sends_at.get(mf.src, main.get(mf.src, [])):
                net.arc_out(t, pm)

    if collab:   # the case starts the pools that do not wait for a message; it ends when all started pools have
        pools = [pl for pl in model.pools
                 if any(n.pool == pl and n.kind == "start" and n.id not in triggered for n in model.nodes.values())]
        t0 = net.add_transition("t_start_all", "start the case", bpmn_id="", silent=True)
        net.arc_in("i", t0)
        for pl in pools:
            net.arc_out(t0, begin(pl))
        net.end_places = {finish(pl) for pl in model.pools
                          if any(n.pool == pl and n.kind == "end" for n in model.nodes.values())}
        # a pool created by messages may run once per message, so its end place may count several instances
        net.multi_ends = {finish(pl) for pl in model.pools if pl not in pools and finish(pl) in net.end_places}
        net.place_pool = owner
        net.strict_messages = strict_messages

    for t, pool in terminating:   # terminate end event: the rest of its pool stops
        end_place = finish(pool)
        net.transitions[t].resets = tuple(sorted(p for p, pl in owner.items() if pl == pool and p != end_place)) + \
            (end_place,)

    net.flow_places = fp
    net.m0 = {"i": 1}
    net.mf = {} if collab else {"o": 1}
    for p in net.places.values():
        if p.kind == "resource":
            r = p.id[2:]
            units = model.resources.get(r, 1)
            net.m0[p.id] = units
            net.mf[p.id] = units
    return net


def check_mapping(model, net):
    """Mapping-correctness check (Zhang et al. 2025, Algorithm 1).

    1. element correspondence: every BPMN node has at least one transition and
       every sequence flow has its place;
    2. connectivity: for every flow src -> tgt, its place is an output of a
       transition of src and an input of a transition of tgt.
    Returns a list of error messages (empty = mapping is correct).
    """
    errors = []
    by_node = {}
    for t in net.transitions.values():
        by_node.setdefault(t.bpmn_id, []).append(t.id)
    for n in model.nodes.values():
        if n.id not in by_node:
            errors.append(f"BPMN element '{model.label(n.id)}' has no transition")
    places = getattr(net, "flow_places", {})
    for f in model.flows.values():
        p = places.get(f.id, "p_" + f.id)
        if p not in net.places:
            errors.append(f"sequence flow {f.id} has no place")
            continue
        if not any(p in net.post[t] for t in by_node.get(f.src, [])):
            errors.append(f"flow {f.id}: place not produced by '{model.label(f.src)}'")
        if not any(p in net.pre[t] for t in by_node.get(f.tgt, [])):
            errors.append(f"flow {f.id}: place not consumed by '{model.label(f.tgt)}'")
    for mf in model.messages.values():
        p = getattr(net, "message_places", {}).get(mf.id, "msg_" + mf.id)
        if p not in net.places:
            errors.append(f"message flow {mf.id} has no place")
            continue
        if not any(p in net.post[t] for t in by_node.get(mf.src, [])):
            errors.append(f"message flow {mf.id}: not sent by '{model.label(mf.src)}'")
        if not any(p in net.pre[t] for t in by_node.get(mf.tgt, [])):
            errors.append(f"message flow {mf.id}: not received by '{model.label(mf.tgt)}'")
    return errors
