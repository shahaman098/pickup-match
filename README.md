# Pickup Match

Food redistribution coordinators often field several offers with different collection times and different constraints at each recipient site. Pickup Match makes a first pass over those offers and returns a proposed handoff plan in seconds.

## Demo

Run with Python 3.11 or newer.

```sh
python3 pickup_web.py
```

Open `http://127.0.0.1:5191/`. The **Contention sample** opens with the first-fit and search results side by side, plus each assignment or time that changed. Use **What if a site closes?** to try removing one receiving site. Select **All sites open** to restore the original plan.

**Review sample** demonstrates exceptions. **Multi-site sample** demonstrates a larger batch. **Import JSON** accepts an offers-and-sites file. Select **Build plan** after switching inputs, then **Download plan** to save the same JSON the CLI produces. **Download scenario** saves the closure and its replan together. The server listens on loopback and sends no handoff notifications.

The command-line entry point is also available.

```sh
python3 pickup_match.py competition-demo.json --summary
python3 pickup_match.py multi-site-demo.json --summary
python3 pickup_match.py demo.json
python3 -m unittest -v
```

On the synthetic competition fixture, first fit proposes two consecutive pantry handoffs, 10:00–10:15 and 10:15–10:30 UTC, totalling 12 units. The search matches all three offers and 22 units. The bread goes to the community centre, allowing two consecutive produce handoffs at the pantry. Closing the community centre leaves the 14 produce units scheduled and sends the eight bread units to review. The review sample assigns two offers totalling 23 units and explains the capacity, timing and category exceptions.

The multi-site fixture puts 18 offers in one zone. Six disjoint groups of eligible receiving sites each have three offers. The search assigns all 132 units versus 72 in the first-fit plan.

[Devpost entry](https://devpost.com/software/pickup-match) · [Benchmark methodology and results](BENCHMARK.md)

## Input and output

- `offers` contains the identifier, zone, category, quantity, handoff duration in minutes, and an opening and closing timestamp for each offer.
- `sites` contains the identifier, zone, accepted categories, total capacity in the same units, and opening and closing timestamps for each receiving site.
- Each offer stays together and keeps its requested handoff duration. The planner counts one receiving lane per site and treats capacity as a total across the supplied offers.
- The planner groups offers that can use a shared receiving site. Groups with disjoint sites can be solved independently. Each group starts with a feasible earliest-deadline schedule and then searches assignments and handoff sequences. The objective maximizes units first and accepted offers second. An `optimal` result means the search proved the objective for every group.
- Each zone shares a 25,000-state budget across its groups. Contested groups above 16 feasible offers, or groups that exhaust the remaining budget, retain their best feasible plans with `optimal: false`.
- The output lists each unmatched offer with its reason. JSON stays the default, and `--summary` prints the handoff schedule and review list for a coordinator.
- The browser displays UTC dates and times. The downloadable plan retains the original ISO 8601 values and offsets from the scheduler.

### Closure scenario JSON

`pickup-match-scenario-plan.json` records a single simulated site closure.

| Field | Contents |
| --- | --- |
| `schema_version` | `1` |
| `closed_site` | The removed site's original `id` and `capacity`. |
| `all_sites_open` | The original search result for the same input. |
| `plan` | The recalculated plan with that site excluded. It uses the standard plan schema and retains `optimal`, unmatched reasons and remaining capacity. |
| `matched_quantity_delta` and `matched_offers_delta` | The recalculated totals minus the all-sites-open totals. |
| `changed_handoffs` | One row per changed offer with its `offer_id` and original `before` and `after` handoff records. A missing assignment is `null`. Rows change when an assignment is added, removed, moved to another site or moved to another time. |

The download is unavailable while the closure recalculates. If recalculation fails, the last confirmed plan and its download are restored.

The sample uses made-up data. A coordinator validates the suggested handoffs, checks any handling requirements, and assigns drivers or receiving staff.
