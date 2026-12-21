# Evaluation of testset_dev

240 models: 120 sound, 120 with one injected defect (21-148 elements). State-space times are means over 5 runs.

## Detection (ground truth: injected label)

| Method | Models | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| State-space analysis (ours) | 240 | 118 | 0 | 2 | 120 | 1.00 | 0.98 | 0.99 | 0.99 |
| Structural check P1-P6 (ours) | 240 | 120 | 0 | 0 | 120 | 1.00 | 1.00 | 1.00 | 1.00 |
| pm4py WOFLAN (control flow only) | 240 | 100 | 0 | 20 | 120 | 1.00 | 0.83 | 0.91 | 0.92 |

State-space verdicts that were inconclusive (search limit reached, no error found yet): 2; they count as not detected. pm4py did not finish on 0 models (timeout 60 s or refusal).

Agreement with pm4py on control flow (resources removed from both): 238 of 238 models.

## Per defect class

| Class | Models | Found by state space | Pattern reported | Pattern false alarms | Localized (structural) | Localized (diagnosis) | Auto-repaired to sound |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | 20 | 20 | 20 | 6 | 20 | 20 | 20/20 |
| P2 | 20 | 20 | 20 | 0 | 20 | 20 | 20/20 |
| P3 | 20 | 18 | 20 | 0 | 20 | 12 | 20/20 |
| P4 | 20 | 20 | 20 | 0 | 20 | 20 | manual |
| P5 | 20 | 20 | 20 | 0 | 20 | 20 | manual |
| P6 | 20 | 20 | 20 | 0 | 20 | 20 | 20/20 |

Control places on the P6 models kept 4289 of 4289 good states; all arcs weight 1 on 20 of 20 models.

Pattern false alarms on the 120 sound models: 0.

## Running time by model size

| Size (elements) | Models | Median states | Max states | State space, mean ± SD (ms) | Full pipeline, mean (ms) | Peak memory, mean (KB) | pm4py, mean (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Small (20-60) | 83 | 69 | 20000 | 24.3 ± 130.8 | 142.8 | 578 | 161.1 |
| Medium (61-100) | 92 | 157 | 20000 | 67.6 ± 266.5 | 1108.7 | 880 | 416.0 |
| Large (101-150) | 65 | 212 | 20000 | 193.9 ± 547.8 | 6614.4 | 2156 | 1098.9 |

State-space analysis finished within 500 ms on 229 of 240 models.
