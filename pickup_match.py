"""Match donated surplus to local collection sites."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
import json


MAX_SEARCH_OFFERS = 16
MAX_SEARCH_STATES = 25_000


@dataclass(frozen=True)
class Window:
    opens_at: datetime
    closes_at: datetime


@dataclass(frozen=True)
class Offer:
    id: str
    zone: str
    category: str
    quantity: int
    collection_minutes: int
    window: Window


@dataclass(frozen=True)
class Site:
    id: str
    zone: str
    categories: frozenset[str]
    capacity: int
    window: Window


@dataclass(frozen=True)
class Handoff:
    offer: Offer
    site: Site
    window: Window


def required_text(row, field):
    value = row[field]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def count(row, field, minimum=1):
    value = row[field]
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer of at least {minimum}")
    return value


def window(row):
    opens_at, closes_at = (
        datetime.fromisoformat(required_text(row, field))
        for field in ("opens_at", "closes_at")
    )
    if opens_at.utcoffset() is None or closes_at.utcoffset() is None:
        raise ValueError("opens_at and closes_at need ISO 8601 time zones")
    if closes_at <= opens_at:
        raise ValueError("closes_at must be after opens_at")
    return Window(opens_at, closes_at)


def offer(row):
    return Offer(
        required_text(row, "id"),
        required_text(row, "zone"),
        required_text(row, "category"),
        count(row, "quantity"),
        count(row, "collection_minutes"),
        window(row),
    )


def site(row):
    categories = row["categories"]
    if not isinstance(categories, list) or not categories:
        raise ValueError("categories must be a non-empty list")
    return Site(
        required_text(row, "id"),
        required_text(row, "zone"),
        frozenset(required_text({"category": value}, "category") for value in categories),
        count(row, "capacity", minimum=0),
        window(row),
    )


def read_rows(data, name, parse):
    rows = data[name]
    if not isinstance(rows, list):
        raise ValueError(f"{name} must be a list")
    parsed = []
    identities = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"{name}[{index}] must be an object")
        try:
            item = parse(row)
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"{name}[{index}]: {exc}") from exc
        if item.id in identities:
            raise ValueError(f"duplicate ID in {name}: {item.id}")
        identities.add(item.id)
        parsed.append(item)
    return parsed


def common_slot(donation, recipient, available_at=None):
    starts_at = max(donation.window.opens_at, recipient.window.opens_at)
    if available_at is not None:
        starts_at = max(starts_at, available_at)
    closes_at = min(donation.window.closes_at, recipient.window.closes_at)
    duration = timedelta(minutes=donation.collection_minutes)
    if duration > closes_at - starts_at:
        return None
    return Window(starts_at, starts_at + duration)


def greedy_handoffs(offers, sites, choices):
    left = [recipient.capacity for recipient in sites]
    available = [recipient.window.opens_at for recipient in sites]
    handoffs = []
    for donation, possible in zip(offers, choices):
        candidates = []
        for index in possible:
            if left[index] >= donation.quantity:
                slot = common_slot(donation, sites[index], available[index])
                if slot is not None:
                    candidates.append((slot.opens_at, left[index], sites[index].id, index, slot))
        if candidates:
            _, _, _, index, slot = min(candidates)
            left[index] -= donation.quantity
            available[index] = slot.closes_at
            handoffs.append(Handoff(donation, sites[index], slot))
    return handoffs


def independent_components(choices):
    offers_for_site = defaultdict(list)
    for offer_index, sites in enumerate(choices):
        for site_index in sites:
            offers_for_site[site_index].append(offer_index)

    seen = set()
    for first in range(len(choices)):
        if first in seen:
            continue
        seen.add(first)
        pending = [first]
        offer_indices = []
        site_indices = set()
        while pending:
            offer_index = pending.pop()
            offer_indices.append(offer_index)
            for site_index in choices[offer_index]:
                if site_index in site_indices:
                    continue
                site_indices.add(site_index)
                for neighbour in offers_for_site[site_index]:
                    if neighbour not in seen:
                        seen.add(neighbour)
                        pending.append(neighbour)
        yield sorted(offer_indices), sorted(site_indices)


def plan_component(feasible, sites, choices, state_limit):
    best = greedy_handoffs(feasible, sites, choices)
    best_score = (sum(item.offer.quantity for item in best), len(best))
    total_quantity = sum(donation.quantity for donation in feasible)
    upper_score = (total_quantity, len(feasible))
    if best_score == upper_score:
        return best, True, 0
    if len(feasible) > MAX_SEARCH_OFFERS:
        return best, False, 0

    left = [recipient.capacity for recipient in sites]
    available = [recipient.window.opens_at for recipient in sites]
    trail = []
    visited = set()

    def visit(mask, quantity):
        nonlocal best, best_score
        score = (quantity, len(trail))
        if score > best_score:
            best_score = score
            best = trail.copy()
        maximum_quantity = min(total_quantity, quantity + sum(left))
        if (maximum_quantity, len(feasible)) <= best_score:
            return True
        state = (mask, tuple(left), tuple(available))
        if state in visited:
            return True
        if len(visited) >= state_limit:
            return False
        visited.add(state)
        # Every feasible site sequence has a schedule obtained by starting each
        # handoff as early as its release time and preceding handoff allow.
        for offer_index, donation in enumerate(feasible):
            bit = 1 << offer_index
            if mask & bit:
                continue
            for recipient_index in choices[offer_index]:
                recipient = sites[recipient_index]
                if donation.quantity > left[recipient_index]:
                    continue
                slot = common_slot(donation, recipient, available[recipient_index])
                if slot is None:
                    continue
                previous = available[recipient_index]
                available[recipient_index] = slot.closes_at
                left[recipient_index] -= donation.quantity
                trail.append(Handoff(donation, recipient, slot))
                complete = visit(mask | bit, quantity + donation.quantity)
                trail.pop()
                left[recipient_index] += donation.quantity
                available[recipient_index] = previous
                if best_score == upper_score:
                    return True
                if not complete:
                    return False
        return True

    complete = visit(0, 0)
    return best, complete, len(visited)


def plan_zone(offers, sites, state_limit):
    feasible = []
    choices = []
    for donation in offers:
        possible = [index for index, recipient in enumerate(sites)
                    if donation.category in recipient.categories and donation.quantity <= recipient.capacity
                    and common_slot(donation, recipient) is not None]
        if possible:
            feasible.append(donation)
            choices.append(possible)

    handoffs = []
    optimal = True
    for offer_indices, site_indices in independent_components(choices):
        local_sites = {index: position for position, index in enumerate(site_indices)}
        plan, complete, visited = plan_component(
            [feasible[index] for index in offer_indices],
            [sites[index] for index in site_indices],
            [[local_sites[site_index] for site_index in choices[index]] for index in offer_indices],
            state_limit,
        )
        handoffs.extend(plan)
        optimal = optimal and complete
        state_limit -= visited
    return handoffs, optimal


def slot_in_plan(donation, recipient, existing):
    available_at = recipient.window.opens_at
    for reservation in existing:
        slot = common_slot(donation, recipient, available_at)
        if slot is None:
            return None
        if slot.closes_at <= reservation.opens_at:
            return slot
        available_at = reservation.closes_at
    return common_slot(donation, recipient, available_at)


def match_offers(offers, sites, *, state_limit=MAX_SEARCH_STATES):
    offers = sorted(offers, key=lambda item: (item.window.closes_at, item.id))
    sites_by_zone = defaultdict(list)
    offers_by_zone = defaultdict(list)
    for recipient in sites:
        sites_by_zone[recipient.zone].append(recipient)
    for donation in offers:
        offers_by_zone[donation.zone].append(donation)

    handoffs = []
    optimal = True
    for zone, local_offers in offers_by_zone.items():
        local_sites = sorted(sites_by_zone[zone], key=lambda item: item.id)
        local_plan, complete = plan_zone(local_offers, local_sites, state_limit)
        handoffs.extend(local_plan)
        optimal = optimal and complete

    remaining = {recipient.id: recipient.capacity for recipient in sites}
    assignments = {handoff.offer.id: handoff for handoff in handoffs}
    reservations = defaultdict(list)
    for handoff in sorted(handoffs, key=lambda item: item.window.opens_at):
        remaining[handoff.site.id] -= handoff.offer.quantity
        reservations[handoff.site.id].append(handoff.window)


    matches = []
    unmatched = []
    for donation in offers:
        handoff = assignments.get(donation.id)
        if handoff is not None:
            matches.append({
                "offer_id": donation.id,
                "site_id": handoff.site.id,
                "quantity": donation.quantity,
                "collection_start": handoff.window.opens_at.isoformat(),
                "collection_end": handoff.window.closes_at.isoformat(),
            })
            continue
        eligible = [
            recipient for recipient in sites_by_zone[donation.zone]
            if donation.category in recipient.categories
        ]
        in_window = [recipient for recipient in eligible if common_slot(donation, recipient) is not None]
        has_room = [recipient for recipient in in_window if remaining[recipient.id] >= donation.quantity]
        if not eligible:
            reason = "no_site_in_zone_accepts_category"
        elif not in_window:
            reason = "no_shared_collection_slot"
        elif not has_room:
            reason = "insufficient_remaining_capacity"
        elif not any(slot_in_plan(donation, recipient, reservations[recipient.id]) for recipient in has_room):
            reason = "no_available_receiving_slot"
        else:
            reason = "not_selected_in_bounded_search"
        unmatched.append({"offer_id": donation.id, "quantity": donation.quantity, "reason": reason})
    return {
        "matches": matches,
        "unmatched": unmatched,
        "remaining_site_capacity": remaining,
        "matched_quantity": sum(handoff.offer.quantity for handoff in handoffs),
        "optimal": optimal,
    }


def summary(report):
    count = len(report["matches"])
    proof = "optimal for the supplied windows" if report["optimal"] else "feasible within the search limit"
    lines = [f"Proposed handoffs  |  {count} offers  |  {report['matched_quantity']} units",
             f"Planner result     |  {proof}", ""]
    for row in sorted(report["matches"], key=lambda item: datetime.fromisoformat(item["collection_start"])):
        start = datetime.fromisoformat(row["collection_start"])
        end = datetime.fromisoformat(row["collection_end"])
        lines.append(f"{start:%d %b %H:%M %z} to {end:%d %b %H:%M %z}  |  "
                     f"{row['offer_id']} -> {row['site_id']} ({row['quantity']} units)")
    if report["unmatched"]:
        lines.extend(["", "Offers for coordinator review"])
        for row in report["unmatched"]:
            reason = row["reason"].replace("_", " ")
            lines.append(f"{row['offer_id']} ({row['quantity']} units)  |  {reason}")
    return "\n".join(lines)


def read_plan_inputs(data):
    if not isinstance(data, dict):
        raise ValueError("the input must be a JSON object")
    return read_rows(data, "offers", offer), read_rows(data, "sites", site)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_file", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument("--summary", action="store_true", help="print a handoff plan for a coordinator")
    args = parser.parse_args()
    try:
        with args.input_file as stream:
            data = json.load(stream)
        results = match_offers(*read_plan_inputs(data))
    except (KeyError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(summary(results) if args.summary else json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
