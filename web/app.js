const $ = (id) => document.getElementById(id);
const sampleSources = {
  contention: { label: "Contention sample", file: "/samples/contention.json" },
  review: { label: "Review sample", file: "/samples/review.json" },
  "multi-site": { label: "Multi-site sample", file: "/samples/multi-site.json" },
};
const reviewReasons = {
  no_site_in_zone_accepts_category: "No receiving site in this zone accepts the category.",
  no_shared_collection_slot: "No shared collection window is long enough.",
  insufficient_remaining_capacity: "Eligible sites have insufficient remaining capacity.",
  no_available_receiving_slot: "The available receiving slots are already assigned.",
  not_selected_in_bounded_search: "The offer was left out of the best plan found within the search limit.",
};
const dateFormatter = new Intl.DateTimeFormat("en-GB", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});
const maxInputBytes = 1024 * 1024;

let source;
let generation = 0;
let downloadUrl;
let openPlan;
let displayedResult;

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function setStatus(message, isError = false) {
  $("status").textContent = message;
  $("status").hidden = !message;
  $("status").classList.toggle("error", isError);
}

function selectSource(selected) {
  generation += 1;
  source = selected;
  $("input-name").textContent = selected.label;
  $("input-name").hidden = Boolean(selected.file);
  for (const id of Object.keys(sampleSources)) {
    $(id).setAttribute("aria-pressed", String(selected === sampleSources[id]));
  }
  $("build").disabled = false;
  clearPlan();
  setStatus("");
}

function clearPlan() {
  openPlan = undefined;
  displayedResult = undefined;
  $("results").hidden = true;
  clearDownload();
}

function clearDownload() {
  const link = $("download");
  link.hidden = true;
  link.removeAttribute("href");
  if (downloadUrl) URL.revokeObjectURL(downloadUrl);
  downloadUrl = undefined;
}

function displayLabel(identifier) {
  if (!source.file) return identifier;
  return identifier[0].toUpperCase() + identifier.slice(1).replaceAll("-", " ");
}

function dateText(iso) {
  return dateFormatter.format(new Date(`${iso.slice(0, 10)}T00:00:00Z`));
}

function timeText(iso) {
  const clock = iso.slice(11, -6);
  return clock.endsWith(":00") ? clock.slice(0, 5) : clock;
}

function slotText(start, end, sharedDate) {
  if (sharedDate) return `${timeText(start)}–${timeText(end)}`;
  if (start.slice(0, 10) === end.slice(0, 10)) {
    return `${dateText(start)}, ${timeText(start)}–${timeText(end)}`;
  }
  return `${dateText(start)}, ${timeText(start)} to ${dateText(end)}, ${timeText(end)}`;
}

function renderSchedule(plan, sites, windows) {
  const grouped = new Map(sites.map((site) => [site.id, []]));
  const activeDates = new Set();
  for (const match of plan.matches) {
    grouped.get(match.site_id).push(match);
    for (const time of windows[match.offer_id]) activeDates.add(time.slice(0, 10));
  }
  const sharedDate = activeDates.size === 1;
  const firstWindow = Object.values(windows)[0];
  $("time-note").textContent = sharedDate ? `${dateText(firstWindow[0])} · All times in UTC` : "All times in UTC";

  const sections = [];
  for (const site of sites) {
    const matches = grouped.get(site.id);
    if (matches.length === 0) continue;
    matches.sort((left, right) => {
      const [a] = windows[left.offer_id];
      const [b] = windows[right.offer_id];
      return a < b ? -1 : Number(a > b);
    });
    const group = element("section", undefined, "site");
    const heading = element("div", undefined, "site-heading");
    const used = site.capacity - plan.remaining_site_capacity[site.id];
    heading.append(element("h3", displayLabel(site.id)), element("span", `${used} of ${site.capacity} units`));
    const list = element("ul", undefined, "handoffs");
    for (const match of matches) {
      const [start, end] = windows[match.offer_id];
      const row = element("li", undefined, "handoff");
      row.append(element("span", slotText(start, end, sharedDate), "time"),
        element("span", displayLabel(match.offer_id)), element("span", `${match.quantity} units`, "units"));
      list.append(row);
    }
    group.append(heading, list);
    sections.push(group);
  }
  if (sections.length === 0) sections.push(element("p", "No handoffs could be scheduled.", "context"));
  $("schedule").replaceChildren(...sections);
}

function renderReview(unmatched, scheduledCount) {
  if (unmatched.length === 0) {
    const message = scheduledCount ? "All offers have a proposed handoff." : "No offers to review.";
    $("review-list").replaceChildren(element("p", message, "context"));
    return;
  }
  const list = element("ul", undefined, "exceptions");
  for (const offer of unmatched) {
    const row = element("li");
    row.append(element("strong", `${displayLabel(offer.offer_id)} · ${offer.quantity} units`),
      element("p", reviewReasons[offer.reason] ?? "Review this offer with a coordinator."));
    list.append(row);
  }
  $("review-list").replaceChildren(list);
}

function comparisonTotal(label, plan) {
  const tile = element("div", undefined, "comparison-total");
  const count = plan.matches.length;
  tile.append(element("span", label), element("strong", `${plan.matched_quantity} units`),
    element("small", `${count} ${count === 1 ? "handoff" : "handoffs"}`));
  return tile;
}

function changedAssignments(before, after) {
  const earlier = new Map(before.plan.matches.map((match) => [match.offer_id, match]));
  const later = new Map(after.plan.matches.map((match) => [match.offer_id, match]));
  const changes = [];
  for (const id of new Set([...earlier.keys(), ...later.keys()])) {
    const first = earlier.get(id);
    const next = later.get(id);
    const firstWindow = first ? before.utc_windows[id] : undefined;
    const nextWindow = next ? after.utc_windows[id] : undefined;
    if (first && next && first.site_id === next.site_id
        && firstWindow[0] === nextWindow[0] && firstWindow[1] === nextWindow[1]) continue;
    changes.push({ id, first, next, firstWindow, nextWindow });
  }
  return changes;
}

function assignmentText(match, window, sharedDate) {
  if (!match) return "Needs review";
  return `${displayLabel(match.site_id)} · ${slotText(...window, sharedDate)}`;
}

function renderChanges(changes) {
  const container = $("plan-changes");
  if (!changes.length) {
    container.replaceChildren(element("p", "No handoff changes.", "comparison-detail"));
    return;
  }
  const dates = new Set(changes.flatMap(({ firstWindow, nextWindow }) =>
    [...(firstWindow ?? []), ...(nextWindow ?? [])].map((time) => time.slice(0, 10))));
  const sharedDate = dates.size === 1;
  const list = element("ul", undefined, "changes");
  for (const { id, first, next, firstWindow, nextWindow } of changes) {
    const row = element("li");
    const path = element("span", undefined, "change-path");
    const arrow = element("span", "→", "change-arrow");
    arrow.setAttribute("aria-hidden", "true");
    const from = element("span", assignmentText(first, firstWindow, sharedDate));
    const to = element("span", assignmentText(next, nextWindow, sharedDate));
    from.prepend(element("span", "Before: ", "visually-hidden"));
    to.prepend(element("span", "After: ", "visually-hidden"));
    path.append(from, arrow, to);
    row.append(element("strong", displayLabel(id)), path);
    list.append(row);
  }
  if (changes.length > 3) {
    const details = element("details", undefined, "change-details");
    details.append(element("summary", `Show ${changes.length} changed handoffs`), list);
    container.replaceChildren(details);
  } else {
    container.replaceChildren(list);
  }
}

function renderComparison(reference, result, changes) {
  const closedSite = result.closed_site;
  const delta = result.plan.matched_quantity - reference.plan.matched_quantity;
  const change = delta ? `${delta > 0 ? "+" : "−"}${Math.abs(delta)} units` : "Same units";
  $("comparison-title").textContent = closedSite ? "Site closure scenario" : "What changed";
  $("comparison-note").textContent = closedSite
    ? `${displayLabel(closedSite.id)} is closed in this simulation. Times in UTC.`
    : "First fit handles offers in deadline order, using the earliest feasible slot. Times in UTC.";
  const badge = element("strong", change, delta < 0 ? "plan-delta loss" : "plan-delta");
  $("comparison-summary").replaceChildren(
    comparisonTotal(closedSite ? "All sites open" : "First fit", reference.plan),
    comparisonTotal(closedSite ? "After closure" : "Search result", result.plan),
    badge,
  );
  renderChanges(changes);
}

function renderDownload(reference, result, changes) {
  const { closed_site: closedSite, plan } = result;
  const payload = closedSite ? {
    schema_version: 1,
    closed_site: closedSite,
    all_sites_open: reference.plan,
    plan,
    matched_quantity_delta: plan.matched_quantity - reference.plan.matched_quantity,
    matched_offers_delta: plan.matches.length - reference.plan.matches.length,
    changed_handoffs: changes.map(({ id, first, next }) => ({
      offer_id: id, before: first ?? null, after: next ?? null,
    })),
  } : plan;

  clearDownload();
  downloadUrl = URL.createObjectURL(new Blob([`${JSON.stringify(payload, null, 2)}\n`], { type: "application/json" }));
  const link = $("download");
  link.href = downloadUrl;
  link.download = closedSite ? "pickup-match-scenario-plan.json" : "pickup-match-plan.json";
  link.textContent = closedSite ? "Download scenario" : "Download plan";
  link.hidden = false;
}

function renderPlan(result) {
  const { closed_site: closedSite, plan, sites, utc_windows: windows } = result;
  const reference = closedSite ? openPlan.result : result.first_fit;
  const changes = changedAssignments(reference, result);
  $("matched-units").textContent = plan.matched_quantity;
  $("scheduled-offers").textContent = plan.matches.length;
  $("review-count").textContent = plan.unmatched.length;
  renderComparison(reference, result, changes);
  renderSchedule(plan, sites, windows);
  renderReview(plan.unmatched, plan.matches.length);
  const note = plan.optimal
    ? "Proposed plan. Confirm handoffs before dispatch."
    : "Search limit reached. Review this feasible plan before dispatch.";
  $("confirmation-note").textContent = closedSite ? `Simulated closure. ${note}` : note;
  renderDownload(reference, result, changes);
  displayedResult = result;
  $("results").hidden = false;
}

async function requestPlan(input, siteToClose) {
  const query = siteToClose ? `?${new URLSearchParams({ closed_site: siteToClose })}` : "";
  const response = await fetch(`/plan${query}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: input,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "The plan could not be built.");
  return result;
}

function loadScenarioSites(sites) {
  const options = sites.map((site) => {
    const option = element("option", displayLabel(site.id));
    option.value = site.id;
    return option;
  });
  $("closed-site").replaceChildren(element("option", "All sites open"), ...options);
  $("closed-site").options[0].value = "";
  $("closed-site").disabled = false;
  $("scenario-control").hidden = options.length === 0;
}

async function simulateClosure() {
  const selector = $("closed-site");
  const selectedSite = selector.value;
  const base = openPlan;
  if (!base) return;
  const current = ++generation;
  if (!selectedSite) {
    renderPlan(base.result);
    setStatus("");
    return;
  }
  clearDownload();
  selector.disabled = true;
  $("build").disabled = true;
  setStatus(`Checking what happens if ${displayLabel(selectedSite)} closes…`);
  try {
    const result = await requestPlan(base.input, selectedSite);
    if (current !== generation) return;
    renderPlan(result);
    setStatus("");
  } catch (error) {
    if (current !== generation) return;
    selector.value = displayedResult.closed_site?.id ?? "";
    renderPlan(displayedResult);
    setStatus(`Could not simulate the closure. ${error.message}`, true);
  } finally {
    if (current === generation) {
      selector.disabled = false;
      $("build").disabled = false;
    }
  }
}

async function build() {
  const current = ++generation;
  const selected = source;
  $("build").disabled = true;
  clearPlan();
  setStatus("Building the handoff plan…");
  try {
    let input = selected.input;
    if (selected.file) {
      const sample = await fetch(selected.file);
      if (!sample.ok) throw new Error("The sample could not be loaded.");
      input = await sample.text();
    }
    if (current !== generation) return;
    const result = await requestPlan(input);
    if (current !== generation) return;
    openPlan = { input, result };
    loadScenarioSites(result.sites);
    renderPlan(result);
    setStatus("");
  } catch (error) {
    if (current !== generation) return;
    $("results").hidden = true;
    setStatus(`Could not build the plan. ${error.message}`, true);
  } finally {
    if (current === generation) $("build").disabled = false;
  }
}

for (const [id, sample] of Object.entries(sampleSources)) {
  $(id).addEventListener("click", () => selectSource(sample));
}
$("build").addEventListener("click", () => void build());
$("closed-site").addEventListener("change", () => void simulateClosure());
$("import").addEventListener("click", () => $("input-file").click());
$("input-file").addEventListener("change", async (event) => {
  const [file] = event.currentTarget.files;
  event.currentTarget.value = "";
  if (!file) return;
  const current = ++generation;
  clearPlan();
  $("build").disabled = true;
  setStatus("Reading the JSON file…");
  try {
    if (file.size > maxInputBytes) throw new Error("Use a JSON file no larger than 1 MiB.");
    const input = await file.text();
    if (current !== generation) return;
    selectSource({ label: file.name, input });
  } catch (error) {
    if (current !== generation) return;
    $("build").disabled = false;
    setStatus(error.message, true);
  }
});

selectSource(sampleSources.contention);
void build();
