from pathlib import Path
import pytest
from src.pipeline import run_pipeline
from src.petri_net import PetriNet
from src.reachability import analyse

MODELS = Path(__file__).resolve().parent.parent / "models"

# model: (sound?, number of deadlocks, structural pattern found, sound after auto-fix)
EXPECTED = {
    "M1_sequential":        (True, 0, set(), None),
    "M2_parallel":          (True, 0, set(), None),
    "M3_wrong_join":        (False, 2, {"P1"}, True),
    "M3_fixed":             (True, 0, set(), None),
    "M4_missing_recovery":  (False, 1, {"P4"}, None),
    "M4_fixed":             (True, 0, set(), None),
    "M5_resource_deadlock": (False, 1, {"P6"}, True),
    "M5_fixed":             (True, 0, set(), None),
    "M6_full_timed":        (True, 0, set(), None),
    "D1_order_fulfilment":  (True, 0, set(), None),
    "D2_insurance_claim":   (False, 2, {"P1"}, True),
    "D3_leave_request":     (False, 0, {"P3"}, True),
    "D4_hospital_admission": (False, 1, {"P6"}, True),
    "D5_purchase_order_loop": (False, 1, {"P2"}, True),
    # complex case: the automatic fixes leave the P4 dead end, which needs a manual redesign
    "C1_complex":           (False, 3, {"P1", "P2", "P3", "P4", "P6"}, False),
    "C1_fixed":             (True, 0, set(), None),
}


@pytest.mark.parametrize("name", EXPECTED)
def test_model(name):
    sound, deadlocks, patterns, sound_after = EXPECTED[name]
    out = run_pipeline((MODELS / f"{name}.bpmn").read_text())
    r = out["result"]
    assert r["sound"] == sound
    assert len(r["deadlocks"]) == deadlocks
    assert {i["code"] for i in out["issues"]} == patterns
    if sound_after is not None:
        assert out["fix"]["result"]["sound"] == sound_after


def test_firing_rule():
    net = PetriNet.from_json('{"places":["a","b"],"transitions":["t"],"arcs":[["a","t"],["t","b"]],'
                             '"initial_marking":{"a":1},"final_marking":{"b":1}}')
    assert net.enabled({"a": 1}) == ["t"]
    assert net.fire("t", {"a": 1}) == {"b": 1}
    assert analyse(net)["sound"]


def test_json_round_trip():
    out = run_pipeline((MODELS / "M2_parallel.bpmn").read_text())
    again = PetriNet.from_json(out["net"].to_json())
    assert analyse(again)["states"] == out["result"]["states"]


# ---- checks taken from the newer literature -------------------------------------------
from src.bpmn_parser import parse_bpmn  # noqa: E402
from src.transformer import bpmn_to_petri, check_mapping  # noqa: E402
from src.evolution import detect_changes, summary  # noqa: E402


@pytest.mark.parametrize("name", EXPECTED)
def test_mapping_correct(name):
    """Zhang et al. 2025, Algorithm 1: every element and connection is mapped."""
    model = parse_bpmn((MODELS / f"{name}.bpmn").read_text())
    assert check_mapping(model, bpmn_to_petri(model)) == []


@pytest.mark.parametrize("name", EXPECTED)
def test_safeness(name):
    """Kraeuter et al. 2024: only D3 (AND-split closed by XOR-join) is unsafe."""
    r = run_pipeline((MODELS / f"{name}.bpmn").read_text())["result"]
    assert r["safe"] == (name != "D3_leave_request")   # C1's P3 is hidden until round 1


@pytest.mark.parametrize("name", ["M5_resource_deadlock", "D4_hospital_admission"])
def test_monitor_maximally_permissive(name):
    """Wang et al. 2023: the monitor keeps every good state and has unit arc weights."""
    pm = run_pipeline((MODELS / f"{name}.bpmn").read_text())["fix"]["permissiveness"]
    assert pm["maximally_permissive"] and pm["unit_weights"]


@pytest.mark.parametrize("name", ["M3_wrong_join", "D2_insurance_claim", "D3_leave_request"])
def test_alternative_split_fix_is_sound(name):
    """Kraeuter et al. 2024: the split-side quick fix is offered and re-verified."""
    alts = run_pipeline((MODELS / f"{name}.bpmn").read_text())["fix"]["alternatives"]
    assert alts and all(a["result"]["sound"] for a in alts)


def test_change_detection_m3():
    """Zhang et al. 2025, Algorithm 2: M3 -> M3_fixed is a single replace."""
    old = parse_bpmn((MODELS / "M3_wrong_join.bpmn").read_text())
    new = parse_bpmn((MODELS / "M3_fixed.bpmn").read_text())
    assert summary(detect_changes(old, new)) == {"insert": 0, "delete": 0, "replace": 1}


def test_truncated_is_inconclusive():
    """A correct model too big for the state limit must not be called unsound."""
    from tools.benchmark_parallel import parallel_model
    r = analyse(bpmn_to_petri(parse_bpmn(parallel_model(15, 1))))
    assert r["truncated"] and r["verdict"] == "inconclusive"


def test_complex_case_rounds():
    """C1 is repaired round by round; each round removes deadlocks and the last one is sound."""
    from tools.complex_case import rounds
    rows, d = rounds()
    assert [r["Deadlocks"] for r in rows] == [3, 2, 1, 0, 0]
    assert [r["Sound"] for r in rows] == ["no", "no", "no", "yes", "yes"]
    assert rows[0]["Dead transitions"] > 0          # defects hidden behind the first ones
    assert d["round3"][3]["maximally_permissive"]   # the control place keeps every good state


# ---- regression tests for edge cases not covered by the bundled models -------------------
from src.simulate import run_cases  # noqa: E402

_HEAD = ('<?xml version="1.0" encoding="UTF-8"?>'
         '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="d"><process id="p">')


def _bpmn(elements, flows, extra_flows="", process_doc=""):
    doc = f"<documentation>{process_doc}</documentation>" if process_doc else ""
    fl = "".join(f'<sequenceFlow id="f{i}" sourceRef="{a}" targetRef="{b}"/>' for i, (a, b) in enumerate(flows))
    return _HEAD + doc + elements + fl + extra_flows + "</process></definitions>"


def _task(tid, doc=""):
    return f'<task id="{tid}" name="{tid}"><documentation>{doc}</documentation></task>' if doc \
        else f'<task id="{tid}" name="{tid}"/>'


def test_truncated_with_improper_completion_is_unsound():
    """A loop that restarts an AND-split puts a second token in the end place long before the
    state limit is hit. That is a definite violation, so the verdict must be unsound."""
    xml = _bpmn('<startEvent id="s"/><parallelGateway id="sp"/><exclusiveGateway id="mg"/><endEvent id="e"/>'
                + _task("A") + _task("B"),
                [("s", "mg"), ("mg", "sp"), ("sp", "A"), ("sp", "B"), ("A", "mg"), ("B", "e")])
    r = analyse(bpmn_to_petri(parse_bpmn(xml)))
    assert r["truncated"] and not r["proper_completion"]
    assert r["verdict"] == "unsound"


def test_atomic_acquire_is_not_p6():
    """A task that takes both resources in one step cannot cause a circular wait,
    whatever order it lists them in."""
    xml = _bpmn('<startEvent id="s"/><parallelGateway id="sp"/><parallelGateway id="jn"/><endEvent id="e"/>'
                + _task("a1", "acquire: r1, r2") + _task("a2", "release: r1, r2")
                + _task("b1", "acquire: r2, r1") + _task("b2", "release: r1, r2"),
                [("s", "sp"), ("sp", "a1"), ("a1", "a2"), ("a2", "jn"),
                 ("sp", "b1"), ("b1", "b2"), ("b2", "jn"), ("jn", "e")],
                process_doc="resources: r1=1, r2=1")
    out = run_pipeline(xml)
    assert out["result"]["sound"]
    assert "P6" not in {i["code"] for i in out["issues"]}


def test_unannotated_branch_gets_the_remaining_probability():
    """'prob: 0.3' on one of two branches leaves 0.7 for the other, not a weight of 1."""
    xml = _bpmn('<startEvent id="s"/><exclusiveGateway id="g"/><exclusiveGateway id="j"/><endEvent id="e"/>'
                + _task("A", "time: 1") + _task("B", "time: 1"),
                [("s", "g"), ("g", "B"), ("A", "j"), ("B", "j"), ("j", "e")],
                extra_flows='<sequenceFlow id="fa" sourceRef="g" targetRef="A">'
                            '<documentation>prob: 0.3</documentation></sequenceFlow>')
    net = bpmn_to_petri(parse_bpmn(xml))
    probs = {t.label: t.prob for t in net.transitions.values() if t.label.startswith("XOR-split:")}
    assert probs == pytest.approx({"XOR-split: fa": 0.3, "XOR-split: f1": 0.7})
    share = run_cases(net, 4000)["fire_counts"]["A"]
    assert 0.27 < share < 0.33


def test_bad_probabilities_give_warnings():
    xml = _bpmn('<startEvent id="s"/><exclusiveGateway id="g"/><exclusiveGateway id="j"/><endEvent id="e"/>'
                + _task("A") + _task("B"),
                [("s", "g"), ("A", "j"), ("B", "j"), ("j", "e")],
                extra_flows='<sequenceFlow id="fa" sourceRef="g" targetRef="A"><documentation>prob: abc'
                            '</documentation></sequenceFlow><sequenceFlow id="fb" sourceRef="g" targetRef="B">'
                            '<documentation>prob: 0.5</documentation></sequenceFlow>')
    model = parse_bpmn(xml)
    assert any("not a number" in w for w in model.warnings)
    bpmn_to_petri(model)   # must not crash on the bad value


def test_split_fix_writes_valid_parallel_gateway():
    """Turning an XOR-split into an AND-split must drop its default flow and the branch conditions."""
    from src.prevention import fix_gateways
    xml = _bpmn('<startEvent id="s"/><exclusiveGateway id="g" default="fb"/><parallelGateway id="j"/>'
                '<endEvent id="e"/>' + _task("A") + _task("B"),
                [("s", "g"), ("A", "j"), ("B", "j"), ("j", "e")],
                extra_flows='<sequenceFlow id="fa" sourceRef="g" targetRef="A"><conditionExpression>${x}'
                            '</conditionExpression></sequenceFlow><sequenceFlow id="fb" sourceRef="g" targetRef="B"/>')
    new_xml, changes = fix_gateways(xml, [{"auto_fix": {"node": "g", "new_kind": "and"}}])
    assert changes
    assert "default=" not in new_xml and "conditionExpression" not in new_xml
    assert run_pipeline(new_xml)["result"]["sound"]


def test_element_without_incoming_flow_is_dead_not_unbounded():
    """A task nothing leads to can never run; it must not fire forever and blow up the state space."""
    xml = _bpmn('<startEvent id="s"/><exclusiveGateway id="m"/><endEvent id="e"/>' + _task("A") + _task("U"),
                [("s", "A"), ("A", "m"), ("U", "m"), ("m", "e")])
    r = analyse(bpmn_to_petri(parse_bpmn(xml)))
    assert not r["truncated"] and not r["unbounded"]
    assert r["verdict"] == "unsound" and "t_U" in r["dead_transitions"]


def test_generated_testset_labels(tmp_path):
    """Generated sound models are sound; every model with an injected defect is not."""
    from tools.generate_testset import generate
    rows = generate(out=tmp_path, seed=7, sound=6, per_defect=2)
    for row in rows:
        verdict = analyse(bpmn_to_petri(parse_bpmn((tmp_path / f"{row['model']}.bpmn").read_text())))["verdict"]
        assert (verdict == "sound") == (row["label"] == "sound"), row["model"]


def test_and_block_inside_loop_is_not_p2():
    """Only an AND-join at a loop's entry is P2; an AND block that merely lies inside a loop is fine."""
    xml = _bpmn('<startEvent id="s"/><exclusiveGateway id="entry"/><parallelGateway id="sp"/>'
                '<parallelGateway id="jn"/><exclusiveGateway id="again"/><endEvent id="e"/>'
                + _task("A") + _task("B"),
                [("s", "entry"), ("entry", "sp"), ("sp", "A"), ("sp", "B"), ("A", "jn"), ("B", "jn"),
                 ("jn", "again"), ("again", "entry"), ("again", "e")])
    out = run_pipeline(xml)
    assert out["result"]["sound"] and out["issues"] == []


def test_improper_completion_points_at_the_merge():
    """D3: the diagnosis names the XOR-merge that lets both parallel branches through."""
    out = run_pipeline((MODELS / "D3_leave_request.bpmn").read_text())
    named = {out["model"].label(n) for c in out["causes"] for n in c["bpmn_nodes"]}
    assert "XOR-merge" in named


# ---- collaborations: pools, message flows and events ------------------------------------
def _collab(pools, messages=()):
    """pools: {pool_id: (elements_xml, [(src, tgt), ...])}; messages: [(src, tgt), ...]."""
    parts = "".join(f'<participant id="part_{p}" name="{p}" processRef="{p}"/>' for p in pools)
    msgs = "".join(f'<messageFlow id="m{i}" sourceRef="{a}" targetRef="{b}"/>' for i, (a, b) in enumerate(messages))
    procs = ""
    for p, (els, flows) in pools.items():
        fl = "".join(f'<sequenceFlow id="{p}_f{i}" sourceRef="{a}" targetRef="{b}"/>' for i, (a, b) in enumerate(flows))
        procs += f'<process id="{p}">{els}{fl}</process>'
    return (_HEAD.replace('<process id="p">', "") + f'<collaboration id="c">{parts}{msgs}</collaboration>'
            + procs + "</definitions>")


MSG_START = '<startEvent id="{}"><messageEventDefinition/></startEvent>'
MSG_CATCH = '<intermediateCatchEvent id="{}"><messageEventDefinition/></intermediateCatchEvent>'
TIMER = '<intermediateCatchEvent id="{}"><timerEventDefinition/></intermediateCatchEvent>'


def test_request_reply_between_pools_is_sound():
    xml = _collab({"A": ('<startEvent id="as"/>' + _task("ask") + MSG_CATCH.format("reply") + '<endEvent id="ae"/>',
                         [("as", "ask"), ("ask", "reply"), ("reply", "ae")]),
                   "B": (MSG_START.format("bs") + _task("answer") + '<endEvent id="be"/>',
                         [("bs", "answer"), ("answer", "be")])},
                  [("ask", "bs"), ("answer", "reply")])
    out = run_pipeline(xml)
    assert len(out["model"].pools) == 2 and len(out["model"].messages) == 2
    assert out["mapping_errors"] == [] and out["result"]["sound"]


def test_circular_message_wait_is_a_deadlock():
    """Each pool waits for the other's message before sending its own."""
    xml = _collab({"A": ('<startEvent id="as"/>' + MSG_CATCH.format("a_wait") + _task("a_send") + '<endEvent id="ae"/>',
                         [("as", "a_wait"), ("a_wait", "a_send"), ("a_send", "ae")]),
                   "B": ('<startEvent id="bs"/>' + MSG_CATCH.format("b_wait") + _task("b_send") + '<endEvent id="be"/>',
                         [("bs", "b_wait"), ("b_wait", "b_send"), ("b_send", "be")])},
                  [("a_send", "b_wait"), ("b_send", "a_wait")])
    r = run_pipeline(xml)["result"]
    assert not r["sound"] and len(r["deadlocks"]) == 1


def test_pool_started_by_a_message_that_never_comes_is_not_a_deadlock():
    """A message start event creates its pool only when the message arrives (Kraeuter et al.'s recourse model)."""
    xml = _collab({"A": ('<startEvent id="as"/><exclusiveGateway id="x"/><exclusiveGateway id="j"/>' + _task("send")
                         + _task("skip") + '<endEvent id="ae"/>',
                         [("as", "x"), ("x", "send"), ("x", "skip"), ("send", "j"), ("skip", "j"), ("j", "ae")]),
                   "B": (MSG_START.format("bs") + _task("work") + '<endEvent id="be"/>', [("bs", "work"), ("work", "be")])},
                  [("send", "bs")])
    r = run_pipeline(xml)["result"]
    assert r["sound"] and not r["dead_markings"]


def test_event_based_gateway_lets_the_first_event_win():
    """Mapped as an XOR-split, A could wait for a message B never sends; as a deferred choice the timer wins."""
    xml = _collab({"A": ('<startEvent id="as"/><eventBasedGateway id="g"/>' + MSG_CATCH.format("msg") + TIMER.format("tm")
                         + '<endEvent id="ae1"/><endEvent id="ae2"/>',
                         [("as", "g"), ("g", "msg"), ("g", "tm"), ("msg", "ae1"), ("tm", "ae2")]),
                   "B": ('<startEvent id="bs"/><exclusiveGateway id="x"/><exclusiveGateway id="j"/>' + _task("send")
                         + _task("skip") + '<endEvent id="be"/>',
                         [("bs", "x"), ("x", "send"), ("x", "skip"), ("send", "j"), ("skip", "j"), ("j", "be")])},
                  [("send", "msg")])
    net = bpmn_to_petri(parse_bpmn(xml), strict_messages=False)
    r = analyse(net)
    assert r["deadlocks"] == [] and r["sound"]
    assert analyse(bpmn_to_petri(parse_bpmn(xml)))["improper"]   # strict: a message B sent may stay unread


def test_terminate_end_event_stops_the_other_branch():
    xml = _bpmn('<startEvent id="s"/><parallelGateway id="sp"/><endEvent id="t">'
                '<terminateEventDefinition/></endEvent><endEvent id="e"/>' + _task("A") + _task("B"),
                [("s", "sp"), ("sp", "A"), ("sp", "B"), ("A", "t"), ("B", "e")])
    r = analyse(bpmn_to_petri(parse_bpmn(xml)))
    assert r["deadlocks"] == [] and r["final_reachable"]


def test_interrupting_boundary_event_is_an_alternative_path():
    xml = _bpmn('<startEvent id="s"/><boundaryEvent id="b" attachedToRef="A"><timerEventDefinition/></boundaryEvent>'
                '<exclusiveGateway id="j"/><endEvent id="e"/>' + _task("A") + _task("Late"),
                [("s", "A"), ("A", "j"), ("b", "Late"), ("Late", "j"), ("j", "e")])
    out = run_pipeline(xml)
    assert out["result"]["sound"] and "P5" not in {i["code"] for i in out["issues"]}


def test_receiver_with_two_senders_needs_one_message():
    """Two message flows into one receive event are alternatives: a message from either sender triggers it."""
    xml = _collab({"A": ('<startEvent id="as"/>' + MSG_CATCH.format("get") + '<endEvent id="ae"/>',
                         [("as", "get"), ("get", "ae")]),
                   "B": ('<startEvent id="bs"/><exclusiveGateway id="x"/><exclusiveGateway id="j"/>' + _task("fast")
                         + _task("slow") + '<endEvent id="be"/>',
                         [("bs", "x"), ("x", "fast"), ("x", "slow"), ("fast", "j"), ("slow", "j"), ("j", "be")])},
                  [("fast", "get"), ("slow", "get")])
    out = run_pipeline(xml)
    assert out["mapping_errors"] == [] and out["result"]["sound"]


def test_pool_created_per_message_may_finish_several_times():
    """Each message to a message start event creates an instance; two finished instances end properly."""
    xml = _collab({"A": ('<startEvent id="as"/>' + _task("order1") + _task("order2") + '<endEvent id="ae"/>',
                         [("as", "order1"), ("order1", "order2"), ("order2", "ae")]),
                   "B": (MSG_START.format("bs") + _task("cook") + '<endEvent id="be"/>', [("bs", "cook"), ("cook", "be")])},
                  [("order1", "bs"), ("order2", "bs")])
    r = run_pipeline(xml)["result"]
    assert r["sound"] and r["proper_completion"]


def test_two_cases_can_deadlock_where_one_cannot():
    """Ward visits: bed then doctor, later doctor then bed. One case is sound; two cases block each other,
    and a control place from the two-case siphon removes the deadlock while keeping every good state."""
    from tools.multi_case import two_case_model
    from src.siphons import problem_siphons
    from src.prevention import add_monitors, permissiveness
    net = bpmn_to_petri(parse_bpmn(two_case_model()))
    assert analyse(net)["sound"]
    two = net.for_cases(2)
    r = analyse(two)
    assert len(r["deadlocks"]) == 1
    fixed, _ = add_monitors(two, problem_siphons(two, r["dead_markings"]))
    fr = analyse(fixed)
    assert fr["sound"] and permissiveness(two, r, fixed, fr)["maximally_permissive"]


def test_or_join_waits_for_the_branches_its_split_started():
    """An OR-split closed by its OR-join is sound; approximating the join as XOR would run C twice."""
    xml = _bpmn('<startEvent id="s"/><inclusiveGateway id="os"/><inclusiveGateway id="oj"/><endEvent id="e"/>'
                + _task("A") + _task("B") + _task("C"),
                [("s", "os"), ("os", "A"), ("os", "B"), ("A", "oj"), ("B", "oj"), ("oj", "C"), ("C", "e")])
    model = parse_bpmn(xml)
    r = analyse(bpmn_to_petri(model))
    assert r["sound"] and model.warnings == []


def test_task_with_two_outgoing_flows_splits_in_parallel():
    """BPMN: an activity with several outgoing flows starts all of them (implicit parallel split)."""
    xml = _bpmn('<startEvent id="s"/><parallelGateway id="j"/><endEvent id="e"/>' + _task("A") + _task("B") + _task("C"),
                [("s", "A"), ("A", "B"), ("A", "C"), ("B", "j"), ("C", "j"), ("j", "e")])
    assert analyse(bpmn_to_petri(parse_bpmn(xml)))["sound"]
