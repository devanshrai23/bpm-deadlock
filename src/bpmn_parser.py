from dataclasses import dataclass, field
import xml.etree.ElementTree as ET

NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"

# BPMN tag  ->  our simple node kind
KIND = {
    "startEvent": "start", "endEvent": "end",
    "exclusiveGateway": "xor", "eventBasedGateway": "event",
    "parallelGateway": "and", "inclusiveGateway": "or",
    "intermediateCatchEvent": "task", "intermediateThrowEvent": "task",
    "subProcess": "task", "callActivity": "task",
}


EVENT_DEFS = {"messageEventDefinition": "message", "timerEventDefinition": "timer",
              "conditionalEventDefinition": "conditional", "signalEventDefinition": "signal",
              "terminateEventDefinition": "terminate", "errorEventDefinition": "error",
              "escalationEventDefinition": "escalation", "linkEventDefinition": "link"}


@dataclass
class Node:
    id: str
    kind: str            # start | end | task | xor | and | or | event (event-based gateway) | boundary
    name: str
    doc: dict = field(default_factory=dict)
    pool: str = ""       # id of the process (pool) the element belongs to
    event: str = ""      # event definition of an event: message, timer, terminate, ...
    attached_to: str = ""  # boundary events: the activity they sit on


@dataclass
class Flow:
    id: str
    src: str
    tgt: str
    name: str = ""
    doc: dict = field(default_factory=dict)


@dataclass
class BpmnModel:
    name: str
    nodes: dict
    flows: dict
    resources: dict
    xml: str
    warnings: list = field(default_factory=list)
    messages: dict = field(default_factory=dict)   # message flows between elements of different pools
    pools: dict = field(default_factory=dict)      # process id -> pool name (more than one = collaboration)

    def incoming(self, node_id):
        return [f for f in self.flows.values() if f.tgt == node_id]

    def outgoing(self, node_id):
        return [f for f in self.flows.values() if f.src == node_id]

    def label(self, node_id):
        n = self.nodes[node_id]
        if n.name:
            return n.name
        if n.kind == "event":
            return "Event-based gateway"
        if n.kind in ("xor", "and", "or"):
            ins, outs = len(self.incoming(node_id)), len(self.outgoing(node_id))
            role = "join" if ins > 1 and outs <= 1 else "split" if outs > 1 and ins <= 1 else "gateway"
            if n.kind == "xor" and role == "join":
                role = "merge"
            return f"{n.kind.upper()}-{role}"
        if n.event:
            return f"{n.event} {n.kind}" if n.kind != "task" else f"{n.event} event"
        return n.kind


def branch_probabilities(model, node_id):
    """Probability of each outgoing flow of an XOR-split, as {flow_id: p}, plus warnings.

    Flows annotated with 'prob:' keep their value. Unannotated flows share what is left
    of 1 equally, so 'prob: 0.3' on one of two branches gives the other 0.7. With no
    annotation at all every branch gets weight 1, i.e. all are equally likely.
    """
    outs = model.outgoing(node_id)
    given, warnings = {}, []
    label = model.label(node_id)
    for f in outs:
        raw = f.doc.get("prob")
        if raw is None:
            continue
        try:
            p = float(raw)
        except ValueError:
            warnings.append(f"Flow '{f.id}' after '{label}': 'prob: {raw}' is not a number and was ignored.")
            continue
        if p < 0:
            warnings.append(f"Flow '{f.id}' after '{label}': negative probability {p} was ignored.")
            continue
        given[f.id] = p
    if not given:
        return {f.id: 1.0 for f in outs}, warnings
    total = sum(given.values())
    rest = [f.id for f in outs if f.id not in given]
    if rest:
        share = max(1.0 - total, 0.0) / len(rest)
        if total >= 1.0:
            warnings.append(f"Branch probabilities after '{label}' already sum to {total:g}, so its "
                            f"unannotated branches get probability 0.")
        return {**given, **{fid: share for fid in rest}}, warnings
    if abs(total - 1.0) > 1e-6:
        warnings.append(f"Branch probabilities after '{label}' sum to {total:g}, not 1; "
                        "they are used as relative weights.")
    return given, warnings


def parse_doc(text):
    """'time: 20; acquire: officer' -> {'time': '20', 'acquire': 'officer'}"""
    out = {}
    if not text:
        return out
    for part in text.replace("\n", ";").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _local(tag):
    return tag.split("}", 1)[1] if "}" in tag else tag


def _doc_of(el):
    d = el.find(f"{{{NS}}}documentation")
    return parse_doc(d.text if d is not None else "")


SKIP = ("documentation", "extensionElements", "laneSet", "textAnnotation", "association", "dataObject",
        "dataObjectReference", "dataStoreReference", "ioSpecification", "property", "dataInputAssociation",
        "dataOutputAssociation", "category", "group")


def _event_def(el):
    for child in el:
        kind = EVENT_DEFS.get(_local(child.tag))
        if kind:
            return kind
    return ""


def _parse_process(proc, nodes, flows, warnings):
    pool = proc.get("id")
    for el in proc:
        tag = _local(el.tag)
        if tag in SKIP:
            continue
        if tag == "sequenceFlow":
            flows[el.get("id")] = Flow(el.get("id"), el.get("sourceRef"), el.get("targetRef"),
                                       el.get("name") or "", _doc_of(el))
            continue
        if tag == "boundaryEvent":
            if el.get("cancelActivity") == "false":
                warnings.append(f"Non-interrupting boundary event '{el.get('id')}' is ignored.")
                continue
            nodes[el.get("id")] = Node(el.get("id"), "boundary", (el.get("name") or "").strip(), _doc_of(el),
                                       pool, _event_def(el), el.get("attachedToRef") or "")
            continue
        kind = KIND.get(tag)
        if kind is None and tag.lower().endswith("task"):
            kind = "task"
        if kind is None:
            warnings.append(f"Element <{tag}> '{el.get('id')}' is not supported and was skipped.")
            continue
        if kind == "or":
            warnings.append(f"Inclusive (OR) gateway '{el.get('id')}': OR-join is approximated as XOR-join.")
        nodes[el.get("id")] = Node(el.get("id"), kind, (el.get("name") or "").strip(), _doc_of(el), pool,
                                   _event_def(el) if "Event" in tag else "")


def _has_flow_nodes(proc):
    return any(_local(el.tag) not in SKIP + ("sequenceFlow",) for el in proc)


def parse_bpmn(xml_text):
    """Parse BPMN XML text and return a BpmnModel.

    A file with one executable pool is read as one process. A collaboration with several pools that hold
    elements is read as a whole: all pools, plus the message flows between their elements.
    """
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    processes = root.findall(f"{{{NS}}}process")
    if not processes:
        raise ValueError("No <bpmn:process> found in this file.")
    filled = [p for p in processes if _has_flow_nodes(p)]
    names = {}
    for collab in root.findall(f"{{{NS}}}collaboration"):
        for part in collab.findall(f"{{{NS}}}participant"):
            if part.get("processRef"):
                names[part.get("processRef")] = part.get("name") or part.get("processRef")

    nodes, flows, warnings = {}, {}, []
    if len(filled) > 1:
        chosen = filled
    else:   # one process: use the first that actually has a start event
        chosen = [next((p for p in processes if p.find(f"{{{NS}}}startEvent") is not None), processes[0])]
    for proc in chosen:
        _parse_process(proc, nodes, flows, warnings)

    # drop flows that point at skipped elements
    for fid in [f for f, fl in flows.items() if fl.src not in nodes or fl.tgt not in nodes]:
        warnings.append(f"Sequence flow '{fid}' connects unsupported elements and was skipped.")
        del flows[fid]

    messages, external = {}, 0
    for collab in root.findall(f"{{{NS}}}collaboration"):
        for mf in collab.findall(f"{{{NS}}}messageFlow"):
            src, tgt = mf.get("sourceRef"), mf.get("targetRef")
            if src in nodes and tgt in nodes and nodes[src].pool != nodes[tgt].pool:
                messages[mf.get("id")] = Flow(mf.get("id"), src, tgt, mf.get("name") or "", _doc_of(mf))
            else:
                external += 1
    if external:
        warnings.append(f"{external} message flow(s) to or from a collapsed pool or an unsupported element are "
                        "treated as the environment: such messages are always available.")

    resources = {}
    for proc in chosen:
        for item in _doc_of(proc).get("resources", "").split(","):
            if "=" in item:
                r, n = item.split("=", 1)
                resources[r.strip()] = int(n.strip())

    first = chosen[0]
    name = first.get("name") or names.get(first.get("id")) or first.get("id")
    if len(chosen) > 1:
        name = " + ".join(names.get(p.get("id"), p.get("name") or p.get("id")) for p in chosen)
    model = BpmnModel(name, nodes, flows, resources, xml_text, warnings, messages,
                      {p.get("id"): names.get(p.get("id"), p.get("name") or p.get("id")) for p in chosen})
    for n in nodes.values():
        if n.kind == "xor" and len(model.outgoing(n.id)) > 1:
            warnings.extend(branch_probabilities(model, n.id)[1])
    return model


def load_bpmn(path):
    with open(path, encoding="utf-8") as fh:
        return parse_bpmn(fh.read())
