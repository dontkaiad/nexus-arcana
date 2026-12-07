// Pure logic of the Atelier UI: labels, money, colours, filters, form <-> API payload. No React, no DOM.
// Codes mirror core/repos/obraz_tables.py. Tested by tests/atelier-logic.test.mjs.

export const TYPES = {
  clothing: "одежда", shoes: "обувь", jewelry: "украшения", perfume: "парфюм",
  hygiene: "гигиена", care: "уход", accessory: "аксессуар",
};
export const STATES = { owned: "есть", wishlist: "вишлист", archived: "архив" };
export const CONDITIONS = { in_use: "носится", repair: "в починке", discard: "на выброс", keepsake: "память" };
export const AVAILABILITY = { in_stock: "есть", running_low: "заканчивается", out: "нет в наличии" };
export const SEASONS = { winter: "зима", spring: "весна", summer: "лето", autumn: "осень" };
export const PRIORITIES = { 1: "высокий", 2: "средний", 3: "низкий" };
export const MEASURE_UNITS = ["см", "мм", "кг", "EU", "размер"];   // mirrors obraz_tables.MEASURE_UNITS
export const PROFILE = { color_type: "Цветотип", figure: "Фигура", wear_rules: "Правила ношения", palette: "Палитра" };
// sidebar sections that are the items list narrowed to a few types
export const GROUPS = {
  jewelry: { title: "Украшения и парфюм", types: ["jewelry", "perfume"] },
  care: { title: "Уход и гигиена", types: ["care", "hygiene"] },
};
export const BUCKETS = [
  { key: "in_use", label: "Носится" }, { key: "repair", label: "В починке" },
  { key: "discard", label: "На выброс" }, { key: "keepsake", label: "Память" },
  { key: "wishlist", label: "Вишлист" }, { key: "archived", label: "Архив" },
];

/** The status section an item belongs to. An owned item without a condition is in use. */
export function bucketOf(item) {
  if (item.state === "owned") return item.condition || "in_use";
  return item.state === "wishlist" ? "wishlist" : "archived";
}

export function plural(n, one, few, many) {
  const mod10 = n % 10, mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return few;
  return many;
}
export const itemsWord = (n) => `${n} ${plural(n, "вещь", "вещи", "вещей")}`;

const NUMBER = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
export const num = (value) => NUMBER.format(value);
export const money = (value) => (value === null || value === undefined ? "—" : `${NUMBER.format(value)} ₽`);
/** For a narrow tile: large sums are shortened to thousands. */
export function moneyShort(value) {
  if (value < 100000) return money(value);
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value / 1000)} тыс.`;
}

/** The paid price, else the cheapest shop link, else null (same rule as the backend). */
export function priceOf(item) {
  if (item.purchase_price !== null && item.purchase_price !== undefined) return item.purchase_price;
  const prices = (item.links || []).map((l) => l.price).filter((p) => p !== null && p !== undefined);
  return prices.length ? Math.min(...prices) : null;
}

/** "1 640,50 ₽" → 1640.5; empty → null; anything else → NaN. */
export function parsePrice(text) {
  const cleaned = String(text ?? "").replace(/[\s₽]/g, "").replace(",", ".");
  if (cleaned === "") return null;
  return /^\d+(\.\d{1,2})?$/.test(cleaned) ? Number(cleaned) : NaN;
}

export const fold = (text) => String(text || "").toLowerCase().replace(/ё/g, "е");

// stem → swatch; order matters ("серебр" before "сер")
const COLOURS = [
  ["серебр", "#C9C5BF"], ["металл", "#C9C5BF"], ["золот", "#B8964F"], ["черн", "#1A1416"], ["графит", "#4A4A4F"],
  ["сер", "#8A8788"], ["бел", "#EDEAE6"], ["молочн", "#E8DFD0"], ["беж", "#C8B49A"], ["коричн", "#6B4A36"],
  ["бордо", "#7A1F34"], ["винн", "#7A1F34"], ["красн", "#A8323E"], ["роз", "#C97B8E"], ["оранж", "#B8662F"],
  ["желт", "#C9A93F"], ["хаки", "#8B8A5C"], ["олив", "#6F7242"], ["зелен", "#3E4A33"], ["голуб", "#7FA3BF"],
  ["син", "#2E4468"], ["фиолет", "#5A3F73"], ["сирен", "#9A84B0"],
];
/** A colour word ("тёмно-зелёный") or "#rrggbb" → swatch colour; unknown → null. */
export function colorHex(name) {
  const text = fold(name).trim();
  if (/^#[0-9a-f]{6}$/.test(text)) return text;
  const words = text.split(/[\s\-/,]+/);
  const found = COLOURS.find(([stem]) => words.some((w) => w.startsWith(stem)));
  return found ? found[1] : null;
}

export function seasonOf(date = new Date()) {
  const month = date.getMonth();
  if (month === 11 || month <= 1) return "winter";
  if (month <= 4) return "spring";
  return month <= 7 ? "summer" : "autumn";
}

export const NO_FILTERS = { q: "", type: "", min: "", max: "", risk: "" };

/** `filters` — the sidebar fields plus optional `group` and `season` codes. */
export function matches(item, filters) {
  const { q = "", type = "", min = "", max = "", risk = "", group = "", season = "" } = filters;
  if (group && !GROUPS[group].types.includes(item.type)) return false;
  if (type && item.type !== type) return false;
  if (season && item.seasons.length && !item.seasons.includes(season)) return false;   // no season = all year
  const price = priceOf(item);
  const low = parsePrice(min), high = parsePrice(max);
  if (low !== null && !Number.isNaN(low) && (price === null || price < low)) return false;
  if (high !== null && !Number.isNaN(high) && (price === null || price > high)) return false;
  if (risk === "-" && item.cat_risk.length) return false;
  if (risk && risk !== "-" && !item.cat_risk.some((tag) => fold(tag) === fold(risk))) return false;
  const haystack = fold([item.name, item.brand, TYPES[item.type], item.notes].filter(Boolean).join(" "));
  return fold(q).split(/\s+/).filter(Boolean).every((word) => haystack.includes(word));
}

export const hasFilters = (filters) => Object.keys(NO_FILTERS).some((key) => filters[key]);

// ── item form ────────────────────────────────────────────────────────────────

const TEXT_FIELDS = ["brand", "color", "wear_notes", "care_notes", "why_this", "usage_notes", "notes"];

export function formFromItem(item, defaults = {}) {
  const source = item || {};
  const form = {
    type: source.type || "clothing", name: source.name || "", state: source.state || "owned",
    condition: source.condition || "", availability: source.availability || "",
    priority: source.priority ? String(source.priority) : "", seasons: [...(source.seasons || [])],
    cat_risk: [...(source.cat_risk || [])], purchased_on: source.purchased_on || "",
    purchase_price: source.purchase_price === null || source.purchase_price === undefined ? "" : String(source.purchase_price),
    link_url: "", link_shop: "", link_price: "",
  };
  for (const key of TEXT_FIELDS) form[key] = source[key] || "";
  return { ...form, ...defaults };
}

/** "когти,  шерсть" typed by hand → appended to the list, without blanks or repeats in any case. */
export function addTags(list, text) {
  const out = [...list];
  for (const raw of String(text || "").split(",")) {
    const tag = raw.trim().replace(/\s+/g, " ");
    if (tag && !out.some((t) => fold(t) === fold(tag))) out.push(tag);
  }
  return out;
}

// ── dropdown keyboard ────────────────────────────────────────────────────────

export function moveIndex(index, key, count) {
  if (!count) return 0;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  const step = key === "ArrowDown" ? 1 : -1;
  return Math.min(count - 1, Math.max(0, index + step));
}

/** The option a typed prefix lands on. One letter repeated walks through the options starting with it. */
export function typeaheadIndex(labels, typed, current) {
  const text = fold(typed);
  const repeated = text.length > 1 && [...text].every((c) => c === text[0]);
  const prefix = repeated ? text[0] : text;
  const start = prefix.length === 1 ? current + 1 : current;
  for (let step = 0; step < labels.length; step += 1) {
    const index = (start + step) % labels.length;
    if (fold(labels[index]).startsWith(prefix)) return index;
  }
  return -1;
}

export const isHttpUrl = (text) => /^https?:\/\/\S+$/i.test(String(text || "").trim());

export function shopFromUrl(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; }
}

/** Form → {payload, link} for the API, or {error}. `isNew` omits empty values so server defaults apply. */
export function payloadFromForm(form, { isNew }) {
  const name = form.name.trim();
  if (!name) return { error: "Нужно название" };
  const price = parsePrice(form.purchase_price);
  if (Number.isNaN(price)) return { error: "Цена покупки — только число" };
  const payload = {
    type: form.type, name, state: form.state, seasons: form.seasons,
    cat_risk: form.cat_risk,
    purchase_price: price, purchased_on: form.purchased_on || null,
    availability: form.availability || null,
    priority: form.state === "wishlist" && form.priority ? Number(form.priority) : null,
  };
  for (const key of TEXT_FIELDS) payload[key] = form[key].trim() || null;
  // an empty condition is not sent: the server keeps the current one or picks "in use" for an owned item
  if (form.state === "wishlist") payload.condition = null;
  else if (form.condition) payload.condition = form.condition;
  if (isNew) {
    for (const [key, value] of Object.entries(payload)) {
      if (value === null || (Array.isArray(value) && !value.length)) delete payload[key];
    }
  }
  const url = form.link_url.trim();
  if (!url) return { payload, link: null };
  if (!isHttpUrl(url)) return { error: "Ссылка должна начинаться с https://" };
  const linkPrice = parsePrice(form.link_price);
  if (Number.isNaN(linkPrice)) return { error: "Цена по ссылке — только число" };
  return { payload, link: { url, shop: form.link_shop.trim() || shopFromUrl(url) || null, price: linkPrice } };
}

// ── card and profile ─────────────────────────────────────────────────────────

export const day = (iso) => (iso ? iso.slice(0, 10).split("-").reverse().join(".") : "");

/** What is known about the item's past. There is no wear log yet. */
export function historyOf(item) {
  const rows = [];
  if (item.purchased_on) {
    const paid = item.purchase_price === null ? "" : ` · ${money(item.purchase_price)}`;
    rows.push({ what: "куплено", when: day(item.purchased_on) + paid });
  }
  rows.push({ what: "добавлено", when: day(item.created_at) });
  if (item.updated_at.slice(0, 16) !== item.created_at.slice(0, 16)) rows.push({ what: "изменено", when: day(item.updated_at) });
  return rows;
}

/** Rows come newest first → one block per type, in dictionary order, with the change against the previous value. */
export function groupMeasurements(rows, types) {
  const groups = new Map();
  for (const row of rows) {
    if (!groups.has(row.type_id)) groups.set(row.type_id, []);
    groups.get(row.type_id).push(row);
  }
  const order = new Map(types.map((t, index) => [t.id, index]));
  return [...groups.entries()]
    .sort(([a], [b]) => (order.get(a) ?? types.length) - (order.get(b) ?? types.length))
    .map(([typeId, history]) => {
      const [latest, previous] = history;
      const delta = previous ? Math.round((latest.value - previous.value) * 100) / 100 : null;
      return { type_id: typeId, name: latest.name, unit: latest.unit, latest, delta, history };
    });
}

/** History (newest first) → chart points oldest first: x by date, y by value. Fewer than two points: null. */
export function chartPoints(history, width, height, pad) {
  if (history.length < 2) return null;
  const rows = [...history].reverse().map((r) => ({ t: Date.parse(r.measured_on), v: r.value }));
  const first = rows[0].t, span = rows[rows.length - 1].t - first || 1;
  const low = Math.min(...rows.map((r) => r.v)), high = Math.max(...rows.map((r) => r.v));
  const round = (n) => Math.round(n * 10) / 10;
  return rows.map((r) => [
    round(pad + ((r.t - first) / span) * (width - 2 * pad)),
    round(high === low ? height / 2 : height - pad - ((r.v - low) / (high - low)) * (height - 2 * pad)),
  ]);
}

export function today(date = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}
