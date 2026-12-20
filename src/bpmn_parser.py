from dataclasses import dataclass, field
import xml.etree.ElementTree as ET

NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"

# BPMN tag  ->  our simple node kind
KIND = {
    "startEvent": "start", "endEvent": "end",
    "exclusiveGateway": "xor", "eventBasedGateway": "xor",
    "parallelGateway": "and", "inclusiveGateway": "or",
    "intermediateCatchEvent": "task", "intermediateThrowEvent": "task",
    "subProcess": "task", "callActivity": "task",
}


@dataclass
class Node:
    id: str
    kind: str            # start | end | task | xor | and | or
    name: str
    doc: dict = field(default_factory=dict)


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

    def incoming(self, node_id):
        return [f for f in self.flows.values() if f.tgt == node_id]

    def outgoing(self, node_id):
        return [f for f in self.flows.values() if f.src == node_id]

    def label(self, node_id):
        n = self.nodes[node_id]
        if n.name:
            return n.name
        if n.kind in ("xor", "and", "or"):
            ins, outs = len(self.incoming(node_id)), len(self.outgoing(node_id))
            role = "join" if ins > 1 and outs <= 1 else "split" if outs > 1 and ins <= 1 else "gateway"
            if n.kind == "xor" and role == "join":
                role = "merge"
            return f"{n.kind.upper()}-{role}"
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


def parse_bpmn(xml_text):
    """Parse BPMN XML text and return a BpmnModel."""
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    processes = root.findall(f"{{{NS}}}process")
    if not processes:
        raise ValueError("No <bpmn:process> found in this file.")
    # use the first process that actually has a start event
    proc = next((p for p in processes if p.find(f"{{{NS}}}startEvent") is not None), processes[0])

    nodes, flows, warnings = {}, {}, []
    for el in proc:
        tag = _local(el.tag)
        if tag in ("documentation", "extensionElements", "laneSet", "textAnnotation",
                   "association", "dataObject", "dataObjectReference", "dataStoreReference"):
            continue
        if tag == "sequenceFlow":
            flows[el.get("id")] = Flow(el.get("id"), el.get("sourceRef"), el.get("targetRef"),
                                       el.get("name") or "", _doc_of(el))
            continue
        if tag == "boundaryEvent":
            warnings.append(f"Boundary event '{el.get('id')}' is ignored.")
            continue
        kind = KIND.get(tag)
        if kind is None and tag.lower().endswith("task"):
            kind = "task"
        if kind is None:
            warnings.append(f"Element <{tag}> '{el.get('id')}' is not supported and was skipped.")
            continue
        if kind == "or":
            warnings.append(f"Inclusive (OR) gateway '{el.get('id')}': OR-join is approximated as XOR-join.")
        nodes[el.get("id")] = Node(el.get("id"), kind, (el.get("name") or "").strip(), _doc_of(el))

    # drop flows that point at skipped elements
    for fid in [f for f, fl in flows.items() if fl.src not in nodes or fl.tgt not in nodes]:
        warnings.append(f"Sequence flow '{fid}' connects unsupported elements and was skipped.")
        del flows[fid]

    resources = {}
    for item in _doc_of(proc).get("resources", "").split(","):
        if "=" in item:
            r, n = item.split("=", 1)
            resources[r.strip()] = int(n.strip())

    model = BpmnModel(proc.get("name") or proc.get("id"), nodes, flows, resources, xml_text, warnings)
    for n in nodes.values():
        if n.kind == "xor" and len(model.outgoing(n.id)) > 1:
            warnings.extend(branch_probabilities(model, n.id)[1])
    return model


def load_bpmn(path):
    with open(path, encoding="utf-8") as fh:
        return parse_bpmn(fh.read())
