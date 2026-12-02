"""Reproducible benchmark for Pickup Match on seeded synthetic scenarios.

Every plan is re-checked by an independent validator. On small instances the
search result is compared against an independent exact solver that enumerates
every assignment and checks each site's sequence with a subset dynamic program.
That oracle shares no scheduling code with pickup_match.py.

    python3 benchmark.py            # writes benchmark-results.json
"""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import product
import json
from math import ceil
import platform
import random
import statistics
import time

from pickup_match import Offer, Site, Window, match_offers

BASE = datetime(2026, 11, 27, 9, tzinfo=timezone.utc)
CATEGORIES = ["produce", "ambient", "chilled"]


def at(minutes):
    return BASE + timedelta(minutes=minutes)


def scenario(seed, offers, sites, tightness):
    """One zone, short windows, finite site capacity.

    tightness scales total site capacity against total offered units
    (0.6 = capacity for roughly 60% of what is offered).
    """
    rng = random.Random(seed)
    offer_rows = []
    for i in range(offers):
        opens = rng.randrange(0, 120, 5)
        minutes = rng.choice([10, 15, 20, 25, 30])
        closes = opens + minutes + rng.randrange(0, 60, 5)
        offer_rows.append(Offer(f"o{i}", "z", rng.choice(CATEGORIES), rng.randint(1, 15), minutes,
                                Window(at(opens), at(closes))))
    total = sum(row.quantity for row in offer_rows)
    shares = [rng.random() + 0.5 for _ in range(sites)]
    site_rows = []
    for j in range(sites):
        accepted = set(rng.sample(CATEGORIES, rng.randint(1, 3)))
        opens = rng.randrange(0, 60, 5)
        site_rows.append(Site(f"s{j}", "z", frozenset(accepted),
                              max(1, round(total * tightness * shares[j] / sum(shares))),
                              Window(at(opens), at(opens + rng.randrange(90, 181, 5)))))
    return offer_rows, site_rows


def to_minutes(value):
    return round((value - BASE).total_seconds() / 60)


def independent_optimum(offers, sites):
    """Exact (units, offers) optimum by enumeration plus per-site sequencing DP."""

    @lru_cache(maxsize=None)
    def sequence_ok(site_index, members):
        recipient = sites[site_index]
        site_open, site_close = to_minutes(recipient.window.opens_at), to_minutes(recipient.window.closes_at)
        jobs = []
        for k in members:
            item = offers[k]
            release = max(site_open, to_minutes(item.window.opens_at))
            deadline = min(site_close, to_minutes(item.window.closes_at))
            jobs.append((release, deadline, item.collection_minutes))
        # finish[mask] = earliest time the jobs in mask can all be done, in any order.
        finish = {0: site_open}
        for mask in range(1, 1 << len(jobs)):
            best = None
            for b, (release, deadline, length) in enumerate(jobs):
                if mask >> b & 1 and finish.get(mask ^ (1 << b)) is not None:
                    end = max(finish[mask ^ (1 << b)], release) + length
                    if end <= deadline and (best is None or end < best):
                        best = end
            finish[mask] = best
        return finish[(1 << len(jobs)) - 1] is not None

    options = [[None] + [j for j, s in enumerate(sites)
                         if s.zone == o.zone and o.category in s.categories and o.quantity <= s.capacity]
               for o in offers]
    best = (0, 0)
    for choice in product(*options):
        load = [0] * len(sites)
        for k, j in enumerate(choice):
            if j is not None:
                load[j] += offers[k].quantity
        if any(load[j] > s.capacity for j, s in enumerate(sites)):
            continue
        score = (sum(offers[k].quantity for k, j in enumerate(choice) if j is not None),
                 sum(j is not None for j in choice))
        if score <= best:
            continue
        if all(sequence_ok(j, tuple(k for k, c in enumerate(choice) if c == j))
               for j in range(len(sites)) if load[j]):
            best = score
    return best


def violations(report, offers, sites):
    """Count constraint breaches in a plan, independently of the planner."""
    by_offer = {o.id: o for o in offers}
    by_site = {s.id: s for s in sites}
    errors = 0
    exported_quantity = 0
    per_site = {s.id: [] for s in sites}
    for row in report["matches"]:
        o, s = by_offer[row["offer_id"]], by_site[row["site_id"]]
        start = datetime.fromisoformat(row["collection_start"])
        end = datetime.fromisoformat(row["collection_end"])
        quantity = row["quantity"]
        if type(quantity) is not int:
            errors += 1
            quantity = 0
        else:
            errors += quantity != o.quantity
        exported_quantity += quantity
        errors += o.zone != s.zone
        errors += o.category not in s.categories
        errors += end - start != timedelta(minutes=o.collection_minutes)
        errors += not (o.window.opens_at <= start and end <= o.window.closes_at)
        errors += not (s.window.opens_at <= start and end <= s.window.closes_at)
        per_site[s.id].append((start, end, quantity))
    for site_id, rows in per_site.items():
        rows.sort()
        errors += sum(q for _, _, q in rows) > by_site[site_id].capacity
        errors += sum(a[1] > b[0] for a, b in zip(rows, rows[1:]))
    errors += len({r["offer_id"] for r in report["matches"]}) != len(report["matches"])
    matched_quantity = report["matched_quantity"]
    errors += type(matched_quantity) is not int or matched_quantity != exported_quantity
    return errors


def timed(offers, sites, **kwargs):
    start = time.perf_counter()
    report = match_offers(offers, sites, **kwargs)
    return report, (time.perf_counter() - start) * 1000


def pct(values, q):
    values = sorted(values)
    return values[ceil(q * len(values)) - 1]


def run_group(label, offers, sites, tightness, seeds, oracle):
    rows = []
    for seed in range(seeds):
        o, s = scenario(seed * 1000 + offers * 10 + sites, offers, sites, tightness)
        search, ms = timed(o, s)
        first_fit, _ = timed(o, s, state_limit=0)
        row = {
            "search_score": (search["matched_quantity"], len(search["matches"])),
            "first_fit_score": (first_fit["matched_quantity"], len(first_fit["matches"])),
            "optimal_flag": search["optimal"],
            "ms": ms,
            "violations": violations(search, o, s) + violations(first_fit, o, s),
        }
        if oracle:
            row["oracle"] = independent_optimum(o, s)
        rows.append(row)

    volume_gains = [r["search_score"][0] - r["first_fit_score"][0]
                    for r in rows if r["search_score"][0] > r["first_fit_score"][0]]
    total_search_units = sum(r["search_score"][0] for r in rows)
    total_first_fit_units = sum(r["first_fit_score"][0] for r in rows)
    result = {
        "group": label,
        "offers": offers,
        "sites": sites,
        "capacity_vs_offered": tightness,
        "scenarios": seeds,
        "constraint_violations": sum(r["violations"] for r in rows),
        "proved_optimal_pct": round(100 * sum(r["optimal_flag"] for r in rows) / seeds, 1),
        "search_beats_first_fit_pct": round(
            100 * sum(r["search_score"] > r["first_fit_score"] for r in rows) / seeds, 1),
        "search_matches_more_units_pct": round(100 * len(volume_gains) / seeds, 1),
        "first_fit_ever_better": sum(r["first_fit_score"] > r["search_score"] for r in rows),
        "total_units_search": total_search_units,
        "total_units_first_fit": total_first_fit_units,
        "uplift_pct_total": round(100 * (total_search_units / total_first_fit_units - 1), 1)
        if total_first_fit_units else None,
        "median_gain_when_improved_units": statistics.median(volume_gains) if volume_gains else 0,
        "runtime_ms_p50": round(pct([r["ms"] for r in rows], 0.5), 2),
        "runtime_ms_p95": round(pct([r["ms"] for r in rows], 0.95), 2),
        "runtime_ms_max": round(max(r["ms"] for r in rows), 2),
    }
    if oracle:
        result["matches_independent_optimum"] = sum(r["search_score"] == r["oracle"] for r in rows)
        result["flagged_optimal_but_wrong"] = sum(
            r["optimal_flag"] and r["search_score"] != r["oracle"] for r in rows)
        result["first_fit_reaches_optimum_pct"] = round(
            100 * sum(r["first_fit_score"] == r["oracle"] for r in rows) / seeds, 1)
        result["first_fit_reaches_optimum_volume_pct"] = round(
            100 * sum(r["first_fit_score"][0] == r["oracle"][0] for r in rows) / seeds, 1)
    return result


def main():
    groups = [
        # Exactness against the independent oracle.
        ("exact-6x2-tight", 6, 2, 0.6, 300, True),
        ("exact-8x3-tight", 8, 3, 0.6, 200, True),
        ("exact-8x3-loose", 8, 3, 1.2, 200, True),
        # Larger zones: no oracle, measure proof rate, gain and runtime.
        ("scale-12x3-tight", 12, 3, 0.6, 100, False),
        ("scale-16x4-tight", 16, 4, 0.6, 100, False),
        ("scale-30x6-tight", 30, 6, 0.6, 50, False),
    ]
    results = [run_group(*g) for g in groups]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "note": "Seeded synthetic scenarios. Not field data.",
        "groups": results,
    }
    with open("benchmark-results.json", "w", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")
    keys = ["group", "scenarios", "constraint_violations", "matches_independent_optimum",
            "flagged_optimal_but_wrong", "proved_optimal_pct", "search_beats_first_fit_pct",
            "search_matches_more_units_pct", "first_fit_reaches_optimum_pct",
            "first_fit_reaches_optimum_volume_pct",
            "first_fit_ever_better", "uplift_pct_total", "median_gain_when_improved_units",
            "runtime_ms_p50", "runtime_ms_p95", "runtime_ms_max"]
    for r in results:
        print(" | ".join(f"{k}={r.get(k, '-')}" for k in keys))


if __name__ == "__main__":
    main()
