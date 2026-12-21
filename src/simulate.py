import heapq
import random
import statistics

def run_case(net, rng, max_steps=5000):
    m = {p: n for p, n in net.m0.items() if n}
    now, running, steps, fired = 0.0, [], 0, []
    while steps < max_steps:
        steps += 1
        enabled = net.enabled(m)
        if enabled:
            weights = [max(net.transitions[t].prob, 1e-9) for t in enabled]
            t = rng.choices(enabled, weights=weights)[0]
            for p, w in net.pre[t].items():
                m[p] -= w
            for p in net.transitions[t].resets:      # terminate: the pool's other work stops now
                m[p] = 0
                running = [r for r in running if p not in net.post[r[2]]]
                heapq.heapify(running)
            heapq.heappush(running, (now + net.transitions[t].time, steps, t))
            fired.append(t)
            continue
        if not running:
            break
        now, _, t = heapq.heappop(running)
        for p, w in net.post[t].items():
            m[p] = m.get(p, 0) + w
    m = {p: n for p, n in m.items() if n}
    done = net.is_final(m)
    return {"completed": done, "time": now, "fired": fired, "end_marking": m}


def run_cases(net, n=1000, seed=42):
    rng = random.Random(seed)
    runs = [run_case(net, rng) for _ in range(n)]
    ok = [r["time"] for r in runs if r["completed"]]
    counts = {}
    for r in runs:
        for t in r["fired"]:
            counts[t] = counts.get(t, 0) + 1
    return {
        "cases": n,
        "completed": len(ok),
        "stuck": n - len(ok),
        "completion_rate": len(ok) / n,
        "mean_time": statistics.mean(ok) if ok else None,
        "median_time": statistics.median(ok) if ok else None,
        "p90_time": sorted(ok)[int(0.9 * (len(ok) - 1))] if ok else None,
        "times": ok,
        "fire_counts": {net.transitions[t].label: c / n for t, c in counts.items()},
    }
