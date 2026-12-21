# Evaluation of testset

240 models: 120 sound, 120 with one injected defect (20-147 elements). State-space times are means over 5 runs.

## Detection (ground truth: injected label)

| Method | Models | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| State-space analysis (ours) | 240 | 119 | 0 | 1 | 120 | 1.00 | 0.99 | 1.00 | 1.00 |
| Structural check P1-P6 (ours) | 240 | 120 | 0 | 0 | 120 | 1.00 | 1.00 | 1.00 | 1.00 |
| pm4py WOFLAN (control flow only) | 240 | 100 | 0 | 20 | 120 | 1.00 | 0.83 | 0.91 | 0.92 |

State-space verdicts that were inconclusive (search limit reached, no error found yet): 1; they count as not detected. pm4py did not finish on 0 models (timeout 60 s or refusal).

Agreement with pm4py on control flow (resources removed from both): 239 of 239 models.

## Per defect class

| Class | Models | Found by state space | Pattern reported | Pattern false alarms | Localized (structural) | Localized (diagnosis) | Auto-repaired to sound |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | 20 | 20 | 20 | 1 | 20 | 20 | 20/20 |
| P2 | 20 | 20 | 20 | 0 | 20 | 20 | 20/20 |
| P3 | 20 | 19 | 20 | 0 | 20 | 13 | 20/20 |
| P4 | 20 | 20 | 20 | 0 | 20 | 20 | manual |
| P5 | 20 | 20 | 20 | 0 | 20 | 20 | manual |
| P6 | 20 | 20 | 20 | 0 | 20 | 20 | 20/20 |

Control places on the P6 models kept 3307 of 3307 good states; all arcs weight 1 on 20 of 20 models.

Pattern false alarms on the 120 sound models: 0.

## Running time by model size

| Size (elements) | Models | Median states | Max states | State space, mean ± SD (ms) | Full pipeline, mean (ms) | Peak memory, mean (KB) | pm4py, mean (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Small (20-60) | 71 | 71 | 20000 | 26.4 ± 133.3 | 143.4 | 653 | 170.7 |
| Medium (61-100) | 97 | 146 | 20000 | 52.4 ± 218.0 | 945.0 | 832 | 326.4 |
| Large (101-150) | 72 | 212 | 20000 | 75.4 ± 283.4 | 7429.6 | 863 | 1492.5 |

State-space analysis finished within 500 ms on 232 of 240 models.
