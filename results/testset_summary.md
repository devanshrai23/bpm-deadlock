# Test-set evaluation

240 models: 120 sound, 120 with one injected defect (21-148 elements). State-space times are means over 5 runs.

## Detection (ground truth: injected label)

| Method | Models | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| State-space analysis (ours) | 240 | 118 | 0 | 2 | 120 | 1.00 | 0.98 | 0.99 | 0.99 |
| Structural check P1-P6 (ours) | 240 | 120 | 60 | 0 | 60 | 0.67 | 1.00 | 0.80 | 0.75 |
| pm4py WOFLAN (control flow only) | 240 | 100 | 0 | 20 | 120 | 1.00 | 0.83 | 0.91 | 0.92 |

State-space verdicts that were inconclusive (search limit reached, no error found yet): 2; they count as not detected. pm4py did not finish on 0 models (timeout 60 s or refusal).

Agreement with pm4py on control flow (resources removed from both): 238 of 238 models.

## Per defect class

| Class | Models | Found by state space | Pattern reported | Pattern false alarms | Localized (structural) | Localized (diagnosis) | Auto-repaired to sound |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | 20 | 20 | 20 | 6 | 20 | 20 | 10/20 |
| P2 | 20 | 20 | 20 | 107 | 20 | 20 | 10/20 |
| P3 | 20 | 18 | 20 | 0 | 20 | 0 | 15/20 |
| P4 | 20 | 20 | 20 | 0 | 20 | 20 | 0/9 |
| P5 | 20 | 20 | 20 | 0 | 20 | 20 | 0/11 |
| P6 | 20 | 20 | 20 | 0 | 20 | 20 | 12/20 |

Control places on the P6 models kept 3508 of 3525 good states; all arcs weight 1 on 16 of 16 models.

Pattern false alarms on the 120 sound models: 60.

## Running time by model size

| Size (elements) | Models | Median states | Max states | State space, mean ± SD (ms) | Full pipeline, mean (ms) | Peak memory, mean (KB) | pm4py, mean (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Small (20-60) | 83 | 69 | 20000 | 24.5 ± 123.4 | 310.9 | 579 | 91.4 |
| Medium (61-100) | 92 | 157 | 20000 | 72.6 ± 291.6 | 1659.3 | 882 | 228.9 |
| Large (101-150) | 65 | 212 | 20000 | 216.3 ± 629.6 | 6374.0 | 2155 | 642.4 |

State-space analysis finished within 500 ms on 228 of 240 models.
