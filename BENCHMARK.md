# Pickup Match benchmark

Run `python3 benchmark.py` to regenerate [`benchmark-results.json`](benchmark-results.json). The recorded run took about 40 seconds on 1 December 2026 with Python 3.14.8 on Apple silicon (arm64). The script uses the Python standard library.

## Method

- **Scenarios.** Each seeded scenario has one zone and three food categories. Sites accept one to three categories. Handoffs take 10–30 minutes. Offers open within the first two hours and may close up to 200 minutes after the start. Sites open within the first hour and may close up to 235 minutes after the start. Rounded site capacities total approximately 60% of offered units in tight cases and 120% in loose cases. The benchmark uses synthetic scenarios.
- **Validation.** A separate validator checks each exported handoff's identity, zone, category, quantity and duration against the inputs. It checks the offer and site windows, total site capacity, overlapping handoffs, duplicate offers and whether the reported matched quantity equals the sum of exported quantities.
- **Exactness check.** For scenarios of up to eight offers, an independent solver enumerates assignments and tests each site's feasible sequences with a subset dynamic program. It shares no scheduling code with `pickup_match.py`. The objective maximises units first and handoff count second.
- **Baseline.** First fit (`state_limit=0`) processes offers in deadline order and picks the earliest feasible slot after the bookings already made at each site. This is the comparison the app shows.
- **Timing.** The reported latency measures one search call. The p95 uses the nearest rank. Input parsing, the first-fit comparison, independent checks and HTTP and browser overhead are outside that timing.

## Results

| Scenario group | Runs | Violations | Equals independent optimum | Proved optimal | Search wins on full objective | Search matches more units | Extra units vs first fit | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 6 offers, 2 sites, tight | 300 | 0 | 300 / 300 | 100% | 58.3% | 57.7% | +14.7% | 0.65 ms |
| 8 offers, 3 sites, tight | 200 | 0 | 200 / 200 | 100% | 78.0% | 77.5% | +16.1% | 5.50 ms |
| 8 offers, 3 sites, loose | 200 | 0 | 200 / 200 | 100% | 54.5% | 54.0% | +9.9% | 19.03 ms |
| 12 offers, 3 sites, tight | 100 | 0 | — | 74% | 91.0% | 88.0% | +12.8% | 231.93 ms |
| 16 offers, 4 sites, tight | 100 | 0 | — | 7% | 95.0% | 95.0% | +12.3% | 318.49 ms |
| 30 offers, 6 sites, tight | 50 | 0 | — | 0% | 0% | 0% | +0.0% | 0.40 ms |

The full objective uses handoff count to break ties in matched units. The volume columns count units alone. “Extra units vs first fit” is the percentage increase across the total units scheduled by each strategy in the group.

| Independently checked group | First fit reaches full optimum | First fit matches optimum volume |
| --- | ---: | ---: |
| 6 offers, 2 sites, tight | 41.7% | 42.3% |
| 8 offers, 3 sites, tight | 22.0% | 22.5% |
| 8 offers, 3 sites, loose | 45.5% | 46.0% |

Fixture results, rechecked against the current code:

| Fixture | Search | First fit |
| --- | --- | --- |
| Contention sample | 22 units, 3 handoffs, proved optimal | 12 units, 2 handoffs |
| Review sample | 23 units, 2 handoffs, proved optimal | 22 units, 2 handoffs |
| Multi-site sample | 132 units, 18 handoffs, proved optimal | 72 units, 12 handoffs |

## What this supports

- The validator found zero violations across 1,900 plans from 950 scenarios.
- The search matched the independent optimum in all 700 small scenarios and correctly marked all 700 as proved optimal.
- Across the scenario groups with 6–16 offers, the search matched 9.9–16.1% more units in total than first fit. It retained or improved the full first-fit score in all 950 scenarios.
- The slowest search call in this run took 449.18 ms.

## Limits

- **Large connected groups.** The exact search is capped at 16 feasible offers per connected group. For larger groups, it uses the first-fit plan, marking it optimal only if it schedules all feasible offers. Independent site groups can still be solved separately. The 30-offer benchmark scenarios showed no gain over first fit.
- **Proof at scale.** The planner proved optimality in 74% of the 12-offer scenarios and 7% of the 16-offer scenarios under its 25,000-state budget per zone. Independent verification covered scenarios up to eight offers. A limited result retains a feasible plan at least as good as first fit.
- **Applicability.** The uplift measures performance on these synthetic scenarios. Quantifying operational gains requires real coordinator data and field validation.
- **Model scope.** The planner handles receiving capacity and handoffs. Coordinators check driver availability, travel time and cold chain before dispatch. Each offer stays intact.
