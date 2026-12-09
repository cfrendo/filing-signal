"use strict";

const byId = (id) => document.getElementById(id);
const create = (tag, className, value) => {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== undefined) element.textContent = value;
  return element;
};
const iconPaths = {
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-2.9-5.6 2.9 1.1-6.2L3 9.6l6.2-.9L12 3Z"/>',
  search: '<circle cx="10.8" cy="10.8" r="6.3"/><path d="m16 16 4 4"/>',
  buy: '<path d="m5 17 6-6 4 4 5-7m-5 0h5v5"/>',
  sell: '<path d="m5 7 6 6 4-4 5 7m-5 0h5v-5"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  external: '<path d="M14 4h6v6m0-6-8 8m5 1v6H5V7h6"/>',
  chevron: '<path d="m7 10 5 5 5-5"/>',
  left: '<path d="m14 7-5 5 5 5"/>',
  right: '<path d="m10 7 5 5-5 5"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  document: '<path d="M6 3.5h8l4 4V20H6zM14 3.5V8h4M9 12h6m-6 4h6"/>',
  building: '<path d="m3 8 9-5 9 5M4 10h16M6 10v7m4-7v7m4-7v7m4-7v7M4 20h16"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5m0-8h.01"/>'
};
function icon(name, element = create("span")) {
  element.dataset.icon = name;
  element.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + iconPaths[name] + '</svg>';
  return element;
}
document.querySelectorAll("[data-icon]").forEach((element) => icon(element.dataset.icon, element));

const dayFormatter = new Intl.DateTimeFormat("en-US", {month: "short", day: "numeric", year: "numeric", timeZone: "UTC"});
const periodFormatter = new Intl.DateTimeFormat("en-US", {month: "short", year: "numeric", timeZone: "UTC"});
const monthFormatter = new Intl.DateTimeFormat("en-US", {month: "short", timeZone: "UTC"});
const dollarsFormatter = new Intl.NumberFormat("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 0});
const priceFormatter = new Intl.NumberFormat("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 4});
const integerFormatter = new Intl.NumberFormat("en-US");
const dateFormat = (day) => dayFormatter.format(new Date(day));
const filings = filingFeed.records;
const sourceNames = {"congress": "House", "corporate": "SEC"};
const sourceUpdates = Object.entries(filingFeed.sources);
const hasRefresh = sourceUpdates.some(([, status]) => status.checkedThrough);
const dollars = (amount) => dollarsFormatter.format(amount);
const directionLabel = (record) => record.direction === "buy" ? "Purchase" : "Sale";
const disclosureType = (record) => record.kind === "corporate" ? "SEC Form 4" : "House Periodic Transaction Report";
const recordValue = (record) => record.value ?? (record.minValue + record.maxValue) / 2;
const valueLabel = (record) => record.kind === "corporate" ? dollars(record.value) : dollars(record.minValue) + "–" + dollars(record.maxValue);
const partyNames = {D: "Democratic", R: "Republican", I: "Independent"};
const tickers = new Set(filings.map((record) => record.ticker));
const pageSize = 10;
const storageKey = "filing-signal-watchlist-v1";

function loadWatchlist() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    return new Set(Array.isArray(saved) ? saved.filter((ticker) => tickers.has(ticker)) : []);
  } catch {
    return new Set();
  }
}

const state = {
  view: "overview",
  category: "all",
  page: 1,
  saved: loadWatchlist()
};
const search = byId("search");
const direction = byId("direction");
const sort = byId("sort");
const rows = byId("rows");
const detail = byId("detail");
const exportButton = byId("export");
const navigation = [...document.querySelectorAll("[data-nav]")];
const categoryButtons = [...document.querySelectorAll("[data-category]")];
const sortColumns = {filed: "th-filed", traded: "th-traded", value: "th-value"};
const latest = filings.map((record) => record.filedDate).sort().at(-1);
let detailRecord = null;
let detailTrigger = null;

function drawChart() {
  const counts = new Map();
  for (const record of filings) {
    const key = record.filedDate.slice(0, 7);
    if (!counts.has(key)) counts.set(key, {buy: 0, sell: 0});
    counts.get(key)[record.direction] += 1;
  }
  const months = [...counts.keys()].sort();
  const end = new Date(months.at(-1) + "-01");
  const oldest = new Date(months[0] + "-01");
  const chartStart = new Date(end);
  chartStart.setUTCMonth(chartStart.getUTCMonth() - 5);
  const buckets = [];
  for (const month = oldest > chartStart ? oldest : chartStart; month <= end; month.setUTCMonth(month.getUTCMonth() + 1)) {
    const key = month.toISOString().slice(0, 7);
    buckets.push({month: new Date(month), ...(counts.get(key) ?? {buy: 0, sell: 0})});
  }
  const maximum = Math.max(1, ...buckets.flatMap((bucket) => [bucket.buy, bucket.sell]));
  const chart = byId("chart");
  chart.style.setProperty("--columns", buckets.length);
  chart.setAttribute("aria-label", "Transactions by filing month. " + buckets.map((bucket) =>
    periodFormatter.format(bucket.month) + ": " + bucket.buy + " purchases, " + bucket.sell + " sales"
  ).join(". "));
  for (const bucket of buckets) {
    const group = create("div", "chart-group");
    const bars = create("div", "chart-columns");
    group.setAttribute("aria-hidden", "true");
    for (const side of ["buy", "sell"]) {
      const bar = create("div", "chart-column legend-" + side);
      bar.style.height = (100 * bucket[side] / maximum) + "%";
      bar.title = bucket[side] + (side === "buy" ? " purchases" : " sales") + " · " + periodFormatter.format(bucket.month);
      bars.append(bar);
    }
    group.append(bars, create("div", "chart-month", monthFormatter.format(bucket.month)));
    chart.append(group);
  }
  byId("chart-period").textContent = "Transactions by report month";
}

function renderSummary() {
  const entries = [
    {icon: "document", label: "Transactions", value: filings.length},
    {icon: "buy", label: "Purchases", value: filings.filter((record) => record.direction === "buy").length},
    {icon: "sell", label: "Sales", value: filings.filter((record) => record.direction === "sell").length},
    {icon: "star", label: "Followed tickers", value: state.saved.size, url: "#watchlist"}
  ];
  byId("summary").replaceChildren(...entries.map((entry) => {
    const card = create("div", "stat");
    const image = icon(entry.icon, create("span", "stat-icon"));
    const copy = entry.url ? create("a") : create("div");
    if (entry.url) copy.href = entry.url;
    copy.append(create("span", "stat-label", entry.label), create("strong", "", entry.value));
    card.append(image, copy);
    return card;
  }));
}

function followButton(ticker, onChange) {
  const button = icon("star", create("button", "icon-button"));
  const followed = state.saved.has(ticker);
  button.type = "button";
  button.dataset.follow = ticker;
  button.setAttribute("aria-pressed", String(followed));
  button.setAttribute("aria-label", "Follow " + ticker);
  button.title = (followed ? "Unfollow " : "Follow ") + ticker;
  button.addEventListener("click", onChange);
  return button;
}

function renderWatchlist() {
  const badge = byId("nav-count");
  badge.hidden = state.saved.size === 0;
  badge.textContent = state.saved.size;
  byId("watchlist-tickers").replaceChildren(...[...state.saved].sort().map((ticker) => {
    const chip = create("div", "watchlist-chip", ticker);
    const remove = icon("close", create("button", "icon-button"));
    remove.type = "button";
    remove.setAttribute("aria-label", "Unfollow " + ticker);
    remove.addEventListener("click", () => {
      toggleFollow(ticker);
      const next = byId("watchlist-tickers").querySelector("button");
      (next ?? (state.saved.size ? search : byId("empty-action"))).focus();
    });
    chip.append(remove);
    return chip;
  }));
}

function toggleFollow(ticker) {
  const followed = state.saved.has(ticker);
  if (followed) state.saved.delete(ticker);
  else state.saved.add(ticker);

  try {
    localStorage.setItem(storageKey, JSON.stringify([...state.saved]));
    byId("announcement").textContent = ticker + (followed ? " removed from" : " added to") + " your watchlist.";
  } catch {
    byId("announcement").textContent = "Watchlist updated for this session. Browser storage is unavailable.";
  }

  renderSummary();
  renderWatchlist();
  renderFeed();
  if (detailRecord) updateDetailFollow();
}

function selectedRecords() {
  const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  return filings.filter((record) => {
    const match = [record.ticker, record.company, record.person, record.role, record.district, partyNames[record.party]].filter(Boolean).join(" ").toLowerCase();
    return (state.view !== "watchlist" || state.saved.has(record.ticker))
      && (state.category === "all" || state.category === record.kind)
      && (direction.value === "all" || direction.value === record.direction)
      && terms.every((term) => match.includes(term));
  }).sort((first, second) => {
    if (sort.value === "value") return recordValue(second) - recordValue(first) || second.filedDate.localeCompare(first.filedDate);
    const key = sort.value === "traded" ? "tradeDate" : "filedDate";
    return second[key].localeCompare(first[key]) || second.tradeDate.localeCompare(first.tradeDate) || recordValue(second) - recordValue(first);
  });
}

function makeRow(record) {
  const tr = create("tr");
  const tickerCell = create("td");
  const tickerWrap = create("div", "ticker-cell");
  const tickerIcon = create("span", "ticker-icon", record.ticker.slice(0, 2));
  tickerIcon.setAttribute("aria-hidden", "true");
  tickerIcon.dataset.tone = String([...record.ticker].reduce((sum, char) => sum + char.charCodeAt(0), 0) % 4);
  const tickerText = create("div");
  const details = create("button", "ticker-button", record.ticker);
  details.type = "button";
  details.dataset.details = record.id;
  details.setAttribute("aria-label", "View " + record.ticker + " trade by " + record.person + " on " + dateFormat(record.tradeDate));
  details.addEventListener("click", () => showDetail(record, details));
  tickerText.append(details, create("span", "row-secondary", record.company));
  tickerWrap.append(tickerIcon, tickerText);
  tickerCell.append(tickerWrap);

  const person = create("td");
  const role = record.kind === "congress"
    ? [record.chamber, record.district].filter(Boolean).join(" · ")
    : record.role;
  person.append(create("span", "reporter", record.person), create("span", "row-secondary", role));

  const side = create("td");
  const status = create("span", "direction direction-" + record.direction);
  status.append(icon(record.direction), directionLabel(record));
  side.append(status);
  const tradeDay = create("td", "", dateFormat(record.tradeDate));
  tradeDay.dataset.label = "Trade date";
  const filingDay = create("td", "", dateFormat(record.filedDate));
  filingDay.dataset.label = "Filed";
  const value = create("td", "value-cell", valueLabel(record));
  value.dataset.label = "Value";
  const follow = create("td");
  follow.append(followButton(record.ticker, (event) => {
    const wasFocused = document.activeElement === event.currentTarget;
    toggleFollow(record.ticker);
    if (!wasFocused) return;
    const updated = [...rows.querySelectorAll("tr")].find((row) => row.querySelector("[data-details]").dataset.details === record.id);
    (updated?.querySelector("[data-follow]") ?? (byId("empty").hidden ? search : byId("empty-action"))).focus();
  }));

  tr.append(tickerCell, person, side, tradeDay, filingDay, value, follow);
  tr.addEventListener("click", (event) => {
    if (!event.target.closest("button")) showDetail(record, details);
  });
  return tr;
}

function renderFeed() {
  const matches = selectedRecords();
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  state.page = Math.min(state.page, pages);
  const start = (state.page - 1) * pageSize;
  rows.replaceChildren(...matches.slice(start, start + pageSize).map(makeRow));
  byId("result-count").textContent = matches.length
    ? "Showing " + (start + 1) + "–" + Math.min(start + pageSize, matches.length) + " of " + matches.length
    : "0 transactions";
  byId("pagination").hidden = pages <= 1;
  byId("page-status").textContent = state.page + " / " + pages;
  byId("previous").disabled = state.page <= 1;
  byId("next").disabled = state.page >= pages;
  byId("empty").hidden = matches.length > 0;
  exportButton.disabled = matches.length === 0;

  const noSaved = state.view === "watchlist" && state.saved.size === 0;
  byId("empty-title").textContent = noSaved ? "Your watchlist is empty" : "No matching transactions";
  byId("empty-description").textContent = noSaved ? "Follow a ticker using the star beside a transaction." : "Try a different search or clear the filters.";
  byId("empty-action").textContent = noSaved ? "Browse transactions" : "Clear filters";
  for (const button of categoryButtons) button.setAttribute("aria-pressed", String(button.dataset.category === state.category));
  for (const [order, header] of Object.entries(sortColumns)) {
    if (sort.value === order) byId(header).setAttribute("aria-sort", "descending");
    else byId(header).removeAttribute("aria-sort");
  }
}

function updateDetailFollow() {
  const button = byId("detail-follow");
  const ticker = detailRecord.ticker;
  const followed = state.saved.has(ticker);
  button.replaceChildren(icon("star"), (followed ? "Unfollow " : "Follow ") + ticker);
}

function showDetail(record, trigger) {
  detailRecord = record;
  detailTrigger = trigger;
  byId("detail-type").textContent = disclosureType(record);
  byId("detail-title").textContent = record.ticker + " · " + directionLabel(record);
  byId("detail-company").textContent = record.company;
  const corporate = record.kind === "corporate";
  const items = [
    ["Reporter", record.person],
    ["Role at filing", record.role],
    ["Trade date", dateFormat(record.tradeDate)],
    ["Filed", dateFormat(record.filedDate)],
    [corporate ? "Calculated value" : "Reported value range", valueLabel(record)]
  ];
  if (corporate) {
    items.push(
      ["Shares", integerFormatter.format(record.shares)],
      [record.lotCount > 1 ? "Weighted average price" : "Reported price", priceFormatter.format(record.price)],
      ["Rule 10b5-1 checkbox", record.plan ? "Checked" : "Unchecked"]
    );
  } else {
    items.push(
      ["Owner", record.owner],
      ["District and party at filing", [record.district, partyNames[record.party]].filter(Boolean).join(" · ")]
    );
  }
  const fields = byId("detail-fields");
  fields.replaceChildren(...items.filter(([, value]) => value).map(([label, value]) => {
    const item = create("div");
    item.append(create("dt", "", label), create("dd", "", value));
    return item;
  }));
  const note = corporate
    ? (record.lotCount > 1 ? record.lotCount + " filing lots combined. " : "") + "Calculated value uses the reported shares and prices."
    : record.notes;
  byId("detail-note").textContent = note ?? "";
  byId("detail-note").hidden = !note;
  byId("detail-source").href = record.source;
  updateDetailFollow();
  detail.showModal();
}

function csvCell(value) {
  if (value === undefined || value === null) return "";
  if (typeof value === "number") return String(value);
  const text = /^[=+@\-\t\r\n]/.test(value) ? "'" + value : String(value);
  return '"' + text.replaceAll('"', '""') + '"';
}

function exportRows() {
  const headers = [
    "Ticker", "Company", "Reporter", "Role at filing", "Disclosure type", "Direction",
    "Trade date", "Filed", "Party", "District", "Owner", "Reported low (USD)", "Reported high (USD)",
    "Calculated value (USD)", "Shares", "Price (USD)", "Rule 10b5-1 checkbox", "Filing lots", "Original filing", "Notes"
  ];
  const entries = selectedRecords().map((record) => [
    record.ticker, record.company, record.person, record.role, disclosureType(record), directionLabel(record),
    record.tradeDate, record.filedDate, partyNames[record.party], record.district, record.owner, record.minValue,
    record.maxValue, record.value, record.shares, record.price, record.plan === undefined ? "" : (record.plan ? "Checked" : "Unchecked"),
    record.lotCount, record.source, record.notes
  ]);
  const csv = [headers, ...entries].map((line) => line.map(csvCell).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
  const link = create("a");
  link.href = url;
  link.download = "filing-signal-" + state.view + ".csv";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function resetFilters() {
  search.value = "";
  direction.value = "all";
  sort.value = "filed";
  state.category = "all";
  state.page = 1;
}

function showView() {
  const locationName = location.hash.slice(1);
  const view = ["watchlist", "sources"].includes(locationName) ? locationName : "overview";
  if (state.view !== view) resetFilters();
  state.view = view;
  for (const name of ["overview", "watchlist", "sources"]) byId(name + "-view").hidden = name !== view;
  byId("transactions").hidden = view === "sources";
  for (const link of navigation) {
    if (link.dataset.nav === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  byId("transactions-title").textContent = view === "watchlist" ? "Watchlist transactions" : "Transaction feed";
  byId("transactions-description").textContent = view === "watchlist"
    ? "Filter disclosures for the tickers you follow."
    : (hasRefresh ? "Latest filing " : "Historical sample · latest filing ") + dateFormat(latest);
  renderFeed();
  if (locationName === "transactions") byId("transactions").scrollIntoView();
  else if (locationName !== "main") window.scrollTo(0, 0);
}

categoryButtons.forEach((button) => button.addEventListener("click", () => {
  state.category = button.dataset.category;
  state.page = 1;
  renderFeed();
}));
for (const [control, event] of [[search, "input"], [direction, "change"], [sort, "change"]]) {
  control.addEventListener(event, () => {
    state.page = 1;
    renderFeed();
  });
}
byId("empty-action").addEventListener("click", () => {
  if (state.view === "watchlist" && state.saved.size === 0) {
    location.hash = "transactions";
    return;
  }
  resetFilters();
  renderFeed();
  search.focus();
});
function movePage(delta) {
  state.page += delta;
  renderFeed();
  byId("transactions").scrollIntoView({block: "start"});
  const currentButton = byId(delta > 0 ? "next" : "previous");
  if (currentButton.disabled) byId(delta > 0 ? "previous" : "next").focus({preventScroll: true});
}
byId("previous").addEventListener("click", () => movePage(-1));
byId("next").addEventListener("click", () => movePage(1));
byId("close-detail").addEventListener("click", () => detail.close());
byId("detail-follow").addEventListener("click", () => toggleFollow(detailRecord.ticker));
detail.addEventListener("click", (event) => {
  if (event.target === detail) detail.close();
});
detail.addEventListener("close", () => {
  const restored = detailTrigger?.isConnected ? detailTrigger : [...rows.querySelectorAll("[data-details]")]
    .find((button) => button.dataset.details === detailRecord?.id);
  (restored ?? (byId("empty").hidden ? search : byId("empty-action"))).focus();
  detailRecord = null;
  detailTrigger = null;
});
exportButton.addEventListener("click", exportRows);
window.addEventListener("hashchange", showView);

byId("feed-badge").textContent = hasRefresh ? "Public filings" : "Historical sample";
byId("feed-status").replaceChildren(...sourceUpdates.map(([kind, status]) =>
  create("li", "", sourceNames[kind] + (status.checkedThrough
    ? " checked through " + dateFormat(status.checkedThrough)
    : " · historical sample"))
));
drawChart();
renderSummary();
renderWatchlist();
showView();
