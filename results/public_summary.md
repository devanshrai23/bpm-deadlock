# BPMN for Research: results

Source: https://github.com/camunda/bpmn-for-research (research use; link kept as required).

Files: 3739; read and analysed: 3732 (99.8%); not read: 7.

Analysed without skipping any element: 3719 (99.7%). Collaborations (several pools): 1519 (40.7%), 1431 of them with message flows.

## Verdicts

| Group | Models | Sound | Unsound | Inconclusive | Sound, relaxed messages |
| --- | --- | --- | --- | --- | --- |
| All | 3732 | 1730 (46.4%) | 1987 (53.2%) | 15 (0.4%) | 1893 (50.7%) |
| Participants | 3722 | 1724 (46.3%) | 1983 (53.3%) | 15 (0.4%) | 1887 (50.7%) |
| Model solutions | 10 | 6 (60.0%) | 4 (40.0%) | 0 (0.0%) | 6 (60.0%) |
| Single pool | 2213 | 1287 (58.2%) | 925 (41.8%) | 1 (0.0%) | 1287 (58.2%) |
| Collaborations | 1519 | 443 (29.2%) | 1062 (69.9%) | 14 (0.9%) | 606 (39.9%) |

Problems in the unsound models (a model can have several): deadlock 1285 (64.7%), dead-steps 840 (42.3%), improper 813 (40.9%), unsafe 275 (13.8%), - 5 (0.3%).

## Structural check against the state space

Of the 1987 unsound models, 1334 have at least one pattern (recall 0.67); of the 1337 models with a pattern, 1334 are unsound (precision 1.00).

Patterns found: P1 135, P2 5, P3 74, P4 1093, P5 714.

## Agreement with pm4py (single-pool models)

pm4py gave a verdict on 1018 of 2213 single-pool models; where both tools gave one, they agree on 943 (92.7%).

Of the 74 disagreements, 70 are in models where a task or start event has several outgoing flows, which BPMN defines as a parallel split and pm4py's importer reads as a choice. Of the other 4: 1 contain OR-gateways, 0 terminate events; ours unsound and pm4py sound in 4.

## Running time

States: median 33, 95th percentile 2164, maximum 20000. State-space analysis: median 0.7 ms, 95th percentile 71.9 ms, maximum 1416 ms; within 500 ms on 3683 (98.7%).
