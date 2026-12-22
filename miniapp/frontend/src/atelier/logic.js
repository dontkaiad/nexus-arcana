// Pure logic of the Atelier UI: labels, money, colours, filters, form <-> API payload. No React, no DOM.
// Codes mirror core/repos/obraz_tables.py. Tested by tests/atelier-logic.test.mjs.

export const TYPES = {
  clothing: "одежда", shoes: "обувь", jewelry: "украшения", perfume: "парфюм",
  hygiene: "гигиена", care: "уход", accessory: "аксессуар",
};
export const STATES = { owned: "есть", wishlist: "вишлист", archived: "архив", rejected: "не брать" };
export const ROLES = { primary: "основное", backup: "запасное", avoid: "не использовать" };
export const SCHEDULES = {                                           // in the order they are shown
  daily_am: "Каждое утро", daily_pm: "Каждый вечер", every_n_days: "Раз в несколько дней", weekly: "Раз в неделю",
  monthly: "Раз в месяц", rare: "Редко",
};
export const SERVICE_KINDS = { salon: "салон", master: "мастер", atelier: "ателье", clinic: "клиника" };
export const SERVICE_STATUSES = { found: "нашла", contacted: "связалась", used: "пользовалась" };
export const DATE_PRECISION = { exact: "точная", approx: "примерная" };
export const CONDITIONS = { in_use: "носится", repair: "в починке", discard: "на выброс", keepsake: "память", selling: "продаю" };
export const AVAILABILITY = { in_stock: "есть", running_low: "заканчивается", out: "нет в наличии" };
export const SEASONS = { winter: "зима", spring: "весна", summer: "лето", autumn: "осень" };
// where a thing is worn; none marked = anywhere. Mirrors core/repos/obraz_tables.py PLACES
export const PLACES = { city: "город", home: "дом", outdoor: "лес и урбекс", gym: "зал" };
export const placesOf = (item) => item?.places || [];
/** «дом», «город, лес и урбекс»; "" when not marked. */
export const placesText = (item) => placesOf(item).map((p) => PLACES[p] || p).join(", ");
export const PRIORITIES = { 1: "срочно", 2: "следом", 3: "может подождать" };
// for care, hygiene and perfume the middle one waits for what she has to run out
export const priorityText = (item) => (item.priority === 2 && CARE_TYPES.includes(item.type) ? "когда закончится" : PRIORITIES[item.priority]);
// what a care thing is for, so a wish can stand in for what runs out: an antiperspirant for an antiperspirant
const CARE_KINDS = [
  ["антиперспирант", /антиперспир|дезодор|(^|[^а-я])dry /], ["паста", /зубн[а-я]* паст|(^|[^а-я])паста/], ["щётка", /насадк|зубн[а-я]* щет/],
  ["бритва", /кассет|станок|бритв/], ["шампунь", /шампун/], ["маска", /маск/], ["кондиционер", /кондиционер|бальзам-конд/],
  ["нить", /зубн[а-я]* нит|floss/], ["умывание", /умыван|cleanser/], ["spf", /spf|солнцезащ/],
];
export function careKind(item) {
  const name = fold(item?.name);
  return CARE_KINDS.find(([, words]) => words.test(name))?.[0] || "";
}

/** Care, hygiene, perfume as a queue by what is at hand: what ran out first (to keep the routine), then what is
 *  running low, the daily base she has none of (priority 1) and a wish that replaces something running out; then what
 *  waits for the current one to end (priority 2). The rest waits below. */
export function careQueue(wishes, owned) {
  const own = owned.filter((i) => CARE_TYPES.includes(i.type) && i.state === "owned");
  const low = new Set(own.filter((i) => i.availability === "out" || i.availability === "running_low").map(careKind).filter(Boolean));
  const care = wishes.filter((w) => CARE_TYPES.includes(w.type));
  const rises = (w) => w.priority === 1 || (w.priority === 2 && low.has(careKind(w)));
  return [
    { key: "out", title: "Закончилось: купить снова", wishes: own.filter((i) => i.availability === "out") },
    { key: "low", title: "Заканчивается", wishes: own.filter((i) => i.availability === "running_low") },
    { key: "urgent", title: "Срочно", wishes: care.filter(rises) },
    { key: "later", title: "Когда закончится то, что есть", wishes: care.filter((w) => w.priority === 2 && !rises(w)) },
  ].filter((tier) => tier.wishes.length);
}

/** The wishlist as a queue: what is needed now, what comes next; the rest waits below. `wishes` are already sorted. */
export function buyQueue(wishes) {
  const capsule = wishes.filter((w) => !CARE_TYPES.includes(w.type));
  return [
    { key: "urgent", title: "Купить срочно", wishes: capsule.filter((w) => w.priority === 1) },
    { key: "next", title: "Следом", wishes: capsule.filter((w) => w.priority === 2) },
  ].filter((tier) => tier.wishes.length);
}
// the offered materials; an own one can be typed in. Mirrors obraz_tables.MATERIALS
export const MATERIALS = [
  "хлопок", "джинса", "лён", "модал", "флис", "шерсть", "нейлон/рипстоп", "трикотаж",
  "натуральная кожа", "стрейч-кожа", "кожзам", "серебро", "титан", "ниобий", "сталь",
];
// colour categories in the picker's order: [code, label, swatch]; `multi` has no single swatch.
// Mirrors obraz_tables.COLOR_CATEGORIES
export const COLOR_CATEGORIES = [
  ["black", "чёрный", "#0B0C0A"], ["graphite", "графит", "#45464A"], ["grey", "серый", "#8E8A7F"],
  ["white", "белый / кость", "#EDE7DA"], ["beige", "бежевый", "#C8B49A"], ["brown", "коричневый", "#6B4A36"],
  ["khaki", "хаки", "#A9A77C"], ["olive", "олива", "#4A4A32"], ["green", "зелёный", "#3E5A3F"],
  ["mustard", "горчичный / жёлтый", "#B8962F"], ["orange", "оранжевый", "#B8662F"], ["red", "красный", "#A8323E"],
  ["burgundy", "бордо", "#6B1A2A"], ["pink", "розовый", "#C97B8E"], ["purple", "фиолетовый", "#5A3F73"],
  ["blue", "синий", "#2E4468"], ["petrol", "петроль", "#0F7C78"], ["turquoise", "бирюзовый", "#5EE6D0"],
  ["silver", "серебро / металл", "#C9C5BF"], ["gold", "золото", "#B8964F"], ["multi", "принт / много цветов", null],
];
const CATEGORY = Object.fromEntries(COLOR_CATEGORIES.map(([code, label, hex]) => [code, { label, hex }]));
export const colorLabel = (code) => CATEGORY[code]?.label || "";

/** The item's swatch: its colour category, else a colour word or #rrggbb in its colour text; unknown → null. */
export function itemHex(item) {
  if (item?.color_category && CATEGORY[item.color_category]) return CATEGORY[item.color_category].hex;
  return colorHex(item?.color);
}

/** The item's colours for its circle: one swatch; for a print or a two-tone thing («чёрно-белая», «петроль / кость,
 * пополам») the colours its shade names, up to three. [] when nothing is known; `print` when it is a print of colours
 * that the shade does not name. */
export function itemColors(item) {
  const hex = itemHex(item);
  if (hex) return { colors: [hex], print: false };
  const shade = fold(item?.color);
  const colors = [];
  for (const word of shade.split(/[\s\-/,+·()]+/).filter(Boolean)) {
    if (word === "и" || word === "с") continue;
    const found = colorHex(word);
    if (found && !colors.includes(found)) colors.push(found);
  }
  return { colors: colors.slice(0, 3), print: item?.color_category === "multi" && !colors.length };
}

/** «чёрный · еле видная бордовая клетка»: the category, then the shade as written (unless it only repeats it). */
export function colorText(item) {
  const label = colorLabel(item?.color_category);
  const shade = String(item?.color || "").trim();
  if (!label) return shade;
  return shade && fold(shade) !== fold(label) ? `${label} · ${shade}` : label;
}

export const MEASURE_UNITS = ["см", "мм", "кг", "EU", "размер"];   // mirrors obraz_tables.MEASURE_UNITS
export const PROFILE = { color_type: "Цветотип", figure: "Фигура", wear_rules: "Правила ношения", palette: "Палитра" };
export const VERDICTS = { fits: "подходит", backup: "запасной", unchecked: "не проверен", rejected: "отклонён" };   // best first
export const TARGETS = {
  item: "вещь", wishlist: "вишлист", routine: "рутина", profile: "профиль", guide: "гайд", measure: "замер",
  look: "образ", target: "норма гардероба", service: "услуга", unmapped: "без места",
};
export const IMPORT_STATUSES = { pending: "ждёт", approved: "одобрен", rejected: "отклонён", committed: "записан", legacy: "в конфликтах" };
export const ORIGINS = { notion: "Notion", gdrive: "Google Drive", file: "файл" };
export const AREAS = ["волосы", "лицо", "тело", "руки", "ногти", "ноги", "губы", "зубы"];
export const CARE_TYPES = ["care", "hygiene", "perfume"];
// sidebar sections that are the items list narrowed to a few types
export const GROUPS = {
  jewelry: { title: "Украшения и парфюм", types: ["jewelry", "perfume"] },
  care: { title: "Уход", types: ["care", "hygiene"] },
};
export const BUCKETS = [
  { key: "in_use", label: "Носится" }, { key: "repair", label: "В починке" },
  { key: "discard", label: "На выброс" }, { key: "selling", label: "Продаю" }, { key: "keepsake", label: "Память" },
  { key: "wishlist", label: "Вишлист" }, { key: "archived", label: "Архив" },
];

/** The types a list of things offers. The wardrobe is everything but care and hygiene: those have their own section. */
export const sectionTypes = (group) => (group ? GROUPS[group].types
  : Object.keys(TYPES).filter((type) => !GROUPS.care.types.includes(type)));
/** Care products are not worn, they are used. */
export const bucketsOf = (group) => (group === "care"
  ? BUCKETS.map((b) => (b.key === "in_use" ? { ...b, label: "В ходу" } : b)) : BUCKETS);
/** What a new thing added from a section starts with. */
export const newItemIn = (group) => (group ? { type: GROUPS[group].types[0] } : {});

/** The status section an item belongs to. An owned item without a condition is in use. */
export function bucketOf(item) {
  if (item.state === "owned") return item.condition || "in_use";
  return item.state;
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
export const CURRENCIES = { RUB: "₽", EUR: "€", USD: "$" };     // mirrors obraz_tables.CURRENCIES
const known = (value) => value !== null && value !== undefined;
export const money = (value, currency = "RUB") => (known(value) ? `${NUMBER.format(value)}\u00a0${CURRENCIES[currency] || "₽"}` : "—");
/** {price, currency, rub} → "120 € ≈ 11 400 ₽"; without a rate only the price as it is. */
export function costText(cost) {
  if (!cost || !known(cost.price)) return "—";
  const asIs = money(cost.price, cost.currency || "RUB");
  return cost.currency && cost.currency !== "RUB" && known(cost.rub) ? `${asIs} ≈ ${money(cost.rub)}` : asIs;
}
/** Of which day the rate behind a converted price is. */
export const rateNote = (cost) => (cost?.rate_date ? `курс на ${cost.rate_date.slice(0, 10).split("-").reverse().join(".")}` : "");
/** {cost, approx, cost_other} → "≈ 45 000 ₽"; what has no rate is added in its own currency. */
export function sumText(total, short = false) {
  const other = Object.entries(total.cost_other || {}).map(([currency, sum]) => money(sum, currency));
  const rubles = `${total.approx ? "≈ " : ""}${(short ? moneyShort : money)(total.cost)}`;
  return [...(total.cost || !other.length ? [rubles] : []), ...other].join(" + ");
}
/** The same shape for a list of items counted on the page. */
export function totalOf(items) {
  const total = { cost: 0, approx: false, cost_other: {}, unpriced: 0 };
  for (const { cost } of items) {
    if (!cost || !known(cost.price)) total.unpriced += 1;
    else if (!known(cost.rub)) total.cost_other[cost.currency] = (total.cost_other[cost.currency] || 0) + cost.price;
    else {
      total.cost += cost.rub;
      total.approx = total.approx || cost.currency !== "RUB";
    }
  }
  return total;
}
/** For a narrow tile: large sums are shortened to thousands. */
export function moneyShort(value) {
  if (value < 100000) return money(value);
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value / 1000)} тыс.`;
}

/** What an item costs in rubles, null when unknown. The rule and the rates are the server's (`item.cost`). */
export const priceOf = (item) => item.cost?.rub ?? null;

/** "1 640,50 ₽" → 1640.5; empty → null; anything else → NaN. */
export function parsePrice(text) {
  const cleaned = String(text ?? "").replace(/[\s₽]/g, "").replace(",", ".");
  if (cleaned === "") return null;
  return /^\d+(\.\d{1,2})?$/.test(cleaned) ? Number(cleaned) : NaN;
}

/** Wishlist order: high, middle, not decided, low; the newest first inside each. */
export function wishlistOrder(a, b) {
  const rank = (item) => (item.priority == null ? 2.5 : item.priority);
  return rank(a) - rank(b) || b.id - a.id;
}

export const fold = (text) => String(text || "").toLowerCase().replace(/ё/g, "е");

// stem → swatch; order matters ("серебр" before "сер")
const COLOURS = [
  ["серебр", "#C9C5BF"], ["металл", "#C9C5BF"], ["золот", "#B8964F"], ["черн", "#121310"], ["графит", "#4A4A4F"],
  ["сер", "#8A8788"], ["бел", "#EDEAE6"], ["молочн", "#E8DFD0"], ["беж", "#C8B49A"], ["коричн", "#6B4A36"],
  ["бордо", "#7A1F34"], ["винн", "#7A1F34"], ["красн", "#A8323E"], ["роз", "#C97B8E"], ["оранж", "#B8662F"],
  ["желт", "#C9A93F"], ["хаки", "#A9A77C"], ["олив", "#6F7242"], ["зелен", "#3E4A33"], ["голуб", "#7FA3BF"],
  ["син", "#2E4468"], ["фиолет", "#5A3F73"], ["сирен", "#9A84B0"],
];
// the brand palette by its own names (brand-book): phrases first, then stems in either language
const BRAND_PHRASES = [["khaki dim", "#4A4A32"], ["void black", "#0B0C0A"]];
const BRAND_COLOURS = [
  ["void", "#0B0C0A"], ["khaki", "#A9A77C"], ["burgundy", "#6B1A2A"], ["teal", "#0F7C78"], ["petrol", "#0F5F63"],
  ["петрол", "#0F5F63"], ["turquoise", "#5EE6D0"], ["бирюз", "#5EE6D0"], ["bone", "#EDE7DA"], ["кост", "#EDE7DA"],
  ["ash", "#8E8A7F"], ["стал", "#8C9196"], ["silver", "#C9C5BF"], ["black", "#0B0C0A"],
];
/** A colour word ("тёмно-зелёный", "Khaki dim") or "#rrggbb" → swatch colour; unknown → null. */
export function colorHex(name) {
  const text = fold(name).trim();
  if (/^#[0-9a-f]{6}$/.test(text)) return text;
  const phrase = BRAND_PHRASES.find(([words]) => text === words || text.startsWith(`${words} `));
  if (phrase) return phrase[1];
  const words = text.split(/[\s\-/,]+/);
  const found = [...BRAND_COLOURS, ...COLOURS].find(([stem]) => words.some((w) => w.startsWith(stem)));
  return found ? found[1] : null;
}

/** A palette line «База: Void black, Khaki (низ, обувь)» → its role, each colour with its swatch, and the note in
 * brackets. A line without a colon is one colour. Colours with no known swatch keep a null hex. */
/** The first colon not inside brackets: «Turquoise (мелко: сигил на кармане)» has none. -1 when there is none. */
function colonOutsideBrackets(text) {
  let depth = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === "(") depth += 1;
    else if (text[i] === ")") depth = Math.max(0, depth - 1);
    else if (text[i] === ":" && depth === 0) return i;
  }
  return -1;
}

export function paletteLine(line) {
  const text = String(line || "").trim();
  const colon = text.indexOf(":");
  const role = colon > 0 ? text.slice(0, colon).trim() : "";
  let rest = colon > 0 ? text.slice(colon + 1).trim() : text;
  const notes = [];
  const second = colonOutsideBrackets(rest);               // «Burgundy, Teal: топы, боди» — after it, where
  if (second > 0) { notes.push(rest.slice(second + 1).trim()); rest = rest.slice(0, second).trim(); }
  // a closing bracket is a note when it lists places («(низ, обувь)»); one or two words qualify the colour («Teal (петроль)»)
  const bracket = rest.match(/\(([^)]*)\)\s*$/);
  if (bracket && (bracket[1].includes(",") || bracket[1].trim().split(/\s+/).length > 2)) {
    notes.unshift(bracket[1].trim()); rest = rest.slice(0, bracket.index).trim();
  }
  let colors = rest.split(/,|\s+и\s+|\s+and\s+/).map((c) => c.trim()).filter(Boolean)
    .map((c) => ({ name: c, hex: colorHex(c) }));
  // words with no colour at the end («одна фактура на образ») are a note, not a colour
  while (colors.length > 1 && !colors[colors.length - 1].hex && colors[colors.length - 1].name.split(/\s+/).length > 1) {
    notes.unshift(colors.pop().name);
  }
  return { role, colors, note: notes.filter(Boolean).join("; ") };
}

/** Text of a profile section as blocks: Markdown tables become rows of cells, the rest paragraphs; **bold** is kept as
 * marked runs. Only these two forms: no HTML, no links. */
export function textBlocks(text) {
  const blocks = [];
  const runs = (line) => line.split(/(\*\*[^*]+\*\*)/).filter(Boolean)
    .map((part) => (/^\*\*[^*]+\*\*$/.test(part) ? { bold: true, text: part.slice(2, -2) } : { bold: false, text: part }));
  let para = [];
  const flush = () => { if (para.length) { blocks.push({ kind: "p", runs: runs(para.join("\n")) }); para = []; } };
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trim();
    if (/^\|.*\|$/.test(line)) {
      flush();
      if (/^\|[\s:|-]+\|$/.test(line)) continue;                          // the |---|---| separator
      const cells = line.slice(1, -1).split("|").map((c) => runs(c.trim()));
      const last = blocks[blocks.length - 1];
      if (last && last.kind === "table") last.rows.push(cells); else blocks.push({ kind: "table", rows: [cells] });
    } else if (!line) {
      flush();
    } else {
      para.push(line);
    }
  }
  flush();
  return blocks;
}

export function seasonOf(date = new Date()) {
  const month = date.getMonth();
  if (month === 11 || month <= 1) return "winter";
  if (month <= 4) return "spring";
  return month <= 7 ? "summer" : "autumn";
}

export const NO_FILTERS = { q: "", type: "", min: "", max: "", risk: "", place: "" };

/** `filters` — the sidebar fields plus optional `group` and `season` codes. */
export function matches(item, filters) {
  const { q = "", type = "", min = "", max = "", risk = "", group = "", season = "", place = "" } = filters;
  if (place === "-" && placesOf(item).length) return false;
  if (place && place !== "-" && !placesOf(item).includes(place)) return false;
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

const TEXT_FIELDS = ["brand", "color", "size", "material", "composition", "wear_notes", "care_notes", "why_this", "usage_notes", "replace_when", "notes"];
const CARE_TEXT = ["volume", "usage_frequency"];

/** The care fields are offered for care types and wherever one of them is already filled. */
export const showsCare = (form) => CARE_TYPES.includes(form.type)
  || [...CARE_TEXT, "opened_on", "expires_on", "routine_order", "uses_per_pack"].some((key) => form[key]) || form.areas.length > 0;

/** "3" → 3; empty → null; anything else → NaN. */
export function parseCount(text) {
  const cleaned = String(text ?? "").trim();
  if (cleaned === "") return null;
  return /^[1-9]\d{0,5}$/.test(cleaned) ? Number(cleaned) : NaN;
}

export function formFromItem(item, defaults = {}) {
  const source = item || {};
  const form = {
    type: source.type || "clothing", name: source.name || "", state: source.state || "owned",
    condition: source.condition || "", availability: source.availability || "",
    priority: source.priority ? String(source.priority) : "", seasons: [...(source.seasons || [])], places: [...(source.places || [])],
    cat_risk: [...(source.cat_risk || [])], purchased_on: source.purchased_on || "",
    purchase_price: source.purchase_price === null || source.purchase_price === undefined ? "" : String(source.purchase_price),
    link_url: "", link_shop: "", link_price: "",
    opened_on: source.opened_on || "", expires_on: source.expires_on || "", areas: [...(source.areas || [])],
    routine_order: source.routine_order ? String(source.routine_order) : "",
    uses_per_pack: source.uses_per_pack ? String(source.uses_per_pack) : "",
    purchase_no: source.purchase_no ? String(source.purchase_no) : "", role: source.role || "",
    currency: source.currency || "RUB", link_currency: "RUB",
    sale_price: source.sale_price === null || source.sale_price === undefined ? "" : String(source.sale_price),
    sale_currency: source.sale_currency || "RUB", sale_where: source.sale_where || "",
    color_category: source.color_category || "",
  };
  for (const key of [...TEXT_FIELDS, ...CARE_TEXT]) form[key] = source[key] || "";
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

/** Dropdown of materials: the list, then own ones already used on things, then the current value if it is new. */
export function materialOptions(known, current) {
  const names = [...MATERIALS];
  for (const name of [...[...known].sort((a, b) => a.localeCompare(b, "ru")), current]) {
    if (name && !names.some((n) => fold(n) === fold(name))) names.push(name);
  }
  // the current value keeps its own spelling, so that it shows as chosen
  const spelled = (name) => (current && fold(name) === fold(current) ? current : name);
  return [{ value: "", label: "не задан" }, ...names.map((name) => ({ value: spelled(name), label: spelled(name) }))];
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

export const PHOTO_MAX_BYTES = 10 * 1024 * 1024;

/** Why a file cannot be the item's photo, checked before it is sent; "" when it can. */
export function photoProblem(file) {
  if (!file) return "Выбери фото";
  if (!String(file.type || "").startsWith("image/")) return "Это не картинка";
  if (!file.size) return "Файл пустой";
  if (file.size > PHOTO_MAX_BYTES) return "Фото больше 10 МБ";
  return "";
}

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
    type: form.type, name, state: form.state, seasons: form.seasons, places: form.places || [],
    cat_risk: form.cat_risk,
    purchase_price: price, currency: form.currency, purchased_on: form.purchased_on || null,
    availability: form.availability || null, role: form.role || null, color_category: form.color_category || null,
    priority: form.state === "wishlist" && form.priority ? Number(form.priority) : null,
  };
  for (const key of TEXT_FIELDS) payload[key] = form[key].trim() || null;
  // fields the form does not show are not sent, so editing never clears them
  if (showsCare(form)) {
    const order = parseCount(form.routine_order);
    const pack = parseCount(form.uses_per_pack ?? "");
    if (Number.isNaN(pack)) return { error: "«Хватает на» — целое число раз" };
    if (Number.isNaN(order)) return { error: "Порядок в рутине — целое число" };
    for (const key of CARE_TEXT) payload[key] = form[key].trim() || null;
    Object.assign(payload, { opened_on: form.opened_on || null, expires_on: form.expires_on || null, areas: form.areas, routine_order: order, uses_per_pack: pack });
  }
  if (form.state === "wishlist") {
    const number = parseCount(form.purchase_no);
    if (Number.isNaN(number)) return { error: "Номер покупки — целое число" };
    payload.purchase_no = number;
  }
  // the sale fields are shown for a thing being sold and sent only then, so another condition never clears them
  if ((form.state === "owned" || form.state === "archived") && form.condition === "selling") {
    const sale = parsePrice(form.sale_price);
    if (Number.isNaN(sale)) return { error: "Цена продажи — только число" };
    Object.assign(payload, { sale_price: sale, sale_currency: form.sale_currency, sale_where: form.sale_where.trim() || null });
  }
  // an empty condition is not sent: the server keeps the current one or picks "in use" for an owned item
  if (form.state === "wishlist" || form.state === "rejected") payload.condition = null;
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
  return { payload, link: { url, shop: form.link_shop.trim() || shopFromUrl(url) || null, price: linkPrice, currency: form.link_currency } };
}

// ── fields not filled yet ────────────────────────────────────────────────────

const WEARABLE = ["clothing", "shoes", "jewelry", "accessory"];
export const ALL_YEAR = Object.keys(SEASONS);
/** All four chosen is "all year"; none chosen is "not said yet" (the season filter shows such a thing always). */
export const seasonsText = (codes) => (codes.length === ALL_YEAR.length ? "круглый год" : codes.map((s) => SEASONS[s]).join(", "));

// What a card asks to fill in, in this order. `types` and `states` say whom a field makes sense for; a filled
// field is shown on the card whatever they say. No cat_risk here: an empty one means "no risk".
export const ITEM_FIELDS = [
  { key: "brand", label: "Бренд", kind: "text", max: 120 },
  { key: "color_category", label: "Цвет", kind: "color", types: WEARABLE },
  { key: "size", label: "Размер", kind: "text", max: 60, types: ["clothing", "shoes", "jewelry"] },
  { key: "material", label: "Материал", kind: "material", types: WEARABLE },
  { key: "composition", label: "Состав", kind: "long", max: 8000 },
  { key: "purchase_price", label: "Цена", kind: "price" },
  { key: "purchased_on", label: "Дата покупки", kind: "date", states: ["owned"] },
  { key: "condition", label: "Состояние", kind: "choice", options: CONDITIONS, states: ["owned"] },
  { key: "seasons", label: "Сезон", kind: "seasons", types: WEARABLE },
  { key: "priority", label: "Приоритет", kind: "choice", options: PRIORITIES, number: true, states: ["wishlist"] },
  { key: "purchase_no", label: "Номер покупки", kind: "count", states: ["wishlist"] },
  { key: "role", label: "Роль", kind: "choice", options: ROLES },
  { key: "availability", label: "Наличие", kind: "choice", options: AVAILABILITY, types: CARE_TYPES },
  { key: "areas", label: "Область", kind: "areas", types: CARE_TYPES },
  { key: "volume", label: "Объём", kind: "text", max: 60, types: CARE_TYPES },
  { key: "usage_frequency", label: "Частота", kind: "text", max: 120, types: CARE_TYPES },
  { key: "routine_order", label: "Порядок в рутине", kind: "count", types: CARE_TYPES },
  { key: "opened_on", label: "Вскрыто", kind: "date", types: CARE_TYPES },
  { key: "expires_on", label: "Годен до", kind: "date", types: CARE_TYPES },
  { key: "wear_notes", label: "Как носить", kind: "long", max: 2000, types: WEARABLE },
  { key: "care_notes", label: "Уход", kind: "long", max: 2000, types: WEARABLE },
  { key: "why_this", label: "Почему эта", kind: "long", max: 2000 },
  { key: "usage_notes", label: "Как использую", kind: "long", max: 2000 },
  { key: "replace_when", label: "Когда менять", kind: "long", max: 1000 },
  { key: "notes", label: "Заметки", kind: "long", max: 4000 },
];
export const LOOK_FIELDS = [
  { key: "scenario", label: "Сценарий", kind: "long", max: 1000 },
  { key: "seasons", label: "Сезон", kind: "seasons" },
  { key: "weather", label: "Погода", kind: "text", max: 200 },
  { key: "notes", label: "Заметки", kind: "long", max: 8000 },
];

export const isBlank = (value) => value === null || value === undefined || value === ""
  || (Array.isArray(value) && !value.length);

export const gapsOf = (item) => ITEM_FIELDS.filter((f) => (!f.types || f.types.includes(item.type))
  && (!f.states || f.states.includes(item.state)) && isBlank(item[f.key]));
export const lookGaps = (look) => LOOK_FIELDS.filter((f) => isBlank(look[f.key]));
export const gapsWord = (n) => `${n} ${plural(n, "пустое", "пустых", "пустых")}`;

/** What was typed into one empty field → {body} for a PATCH, {error}, or {} while there is nothing to save. */
export function gapPatch(field, value, currency = "RUB") {
  const typed = typeof value === "string" ? value.trim() : value;
  if (isBlank(typed)) return {};
  if (field.kind === "price") {
    const price = parsePrice(typed);
    if (Number.isNaN(price)) return { error: "Цена — только число" };
    return price === null ? {} : { body: { [field.key]: price, currency } };
  }
  if (field.kind === "count") {
    const count = parseCount(typed);
    return Number.isNaN(count) ? { error: `${field.label} — целое число` } : { body: { [field.key]: count } };
  }
  return { body: { [field.key]: field.number ? Number(typed) : typed } };
}

// ── card and profile ─────────────────────────────────────────────────────────

export const day = (iso) => (iso ? iso.slice(0, 10).split("-").reverse().join(".") : "");

export const promoText = (until, now = today()) => (until ? `${until >= now ? "акция до" : "акция кончилась"} ${day(until)}` : "");

export const measureDay = (row) => `${row.date_precision === "approx" ? "≈ " : ""}${day(row.measured_on)}`;

/** Routines by how often they are done; the ones without a schedule come last. Empty groups are left out. */
export function groupRoutines(routines) {
  return [...Object.keys(SCHEDULES), null].map((kind) => ({
    kind, title: kind ? SCHEDULES[kind] : "Без расписания",
    routines: routines.filter((r) => (r.schedule_kind || null) === kind),
  })).filter((group) => group.routines.length);
}

/** What is known about the item's past; when it was worn is in `wearFacts`. */
export function historyOf(item) {
  const rows = [];
  if (item.purchased_on) {
    const paid = item.purchase_price === null ? "" : ` · ${costText(item.cost)}`;
    rows.push({ what: "куплено", when: day(item.purchased_on) + paid });
  }
  rows.push({ what: "добавлено", when: day(item.created_at) });
  if (item.updated_at.slice(0, 16) !== item.created_at.slice(0, 16)) rows.push({ what: "изменено", when: day(item.updated_at) });
  return rows;
}

/** The measurements as a journal: one entry per date (newest first), the values of that day in dictionary order. */
export function measureJournal(rows, types) {
  const order = new Map(types.map((t, index) => [t.id, index]));
  const days = new Map();
  for (const row of rows) {
    const key = String(row.measured_on || "").slice(0, 10);
    if (!days.has(key)) days.set(key, { date: key, approx: false, rows: [] });
    const entry = days.get(key);
    entry.rows.push(row);
    if (row.date_precision === "approx") entry.approx = true;
  }
  return [...days.values()]
    .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0))
    .map((entry) => ({ ...entry, rows: entry.rows.sort((a, b) => (order.get(a.type_id) ?? types.length) - (order.get(b.type_id) ?? types.length)) }));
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

// ── import drafts ────────────────────────────────────────────────────────────

export const FIELD_LABELS = {
  name: "Название", title: "Заголовок", type: "Тип вещи", brand: "Бренд", state: "Где она", condition: "Состояние",
  color: "Цвет", color_category: "Категория цвета", seasons: "Сезоны", places: "Где носить", purchase_price: "Цена покупки", currency: "Валюта", purchased_on: "Дата покупки",
  wear_notes: "Как носить", care_notes: "Уход", cat_risk: "Кот-риск", why_this: "Почему эта",
  usage_notes: "Как использую", availability: "Наличие", priority: "Приоритет", notes: "Заметки",
  composition: "Состав", volume: "Объём", opened_on: "Вскрыто", expires_on: "Годен до", areas: "Область",
  usage_frequency: "Частота", routine_order: "Порядок в рутине", purchase_no: "Номер покупки", links: "Ссылки",
  analogs: "Аналоги", attrs: "Дополнительно", steps: "Шаги", periodicity: "Периодичность", section: "Секция",
  content: "Текст", entries: "Список", body_md: "Текст", tags: "Теги", category: "Категория", item_name: "Вещь",
  routine_name: "Рутина", value: "Значение", measured_on: "Дата замера", unit: "Единица", note: "Заметка",
  scenario: "Сценарий", weather: "Погода", items: "Состав образа", text: "Исходный фрагмент",
  url: "Ссылка", shop: "Магазин", price: "Цена", price_date: "Дата цены", checked_on: "Дата цены", verdict: "Вердикт",
  verdict_reason: "Почему", free_text: "Своими словами", item_id: "Вещь №", links_from_import: "Ссылки из импорта",
  analogs_from_import: "Аналоги из импорта", size: "Размер", material: "Материал", role: "Роль",
  replace_when: "Когда менять", promo_until: "Акция до", target_qty: "Сколько нужно", spec: "Что именно",
  kind: "Вид услуги", address: "Адрес", price_note: "Цены", valid_until: "Действует до", status: "Статус",
  schedule_kind: "Расписание", every_n_days: "Каждые N дней", date_precision: "Точность даты",
  steps_from_import: "Шаги из импорта", url_from_import: "Страница из импорта",
};
// the same key means something else for some targets
const TARGET_LABELS = { routine: { condition: "Когда делать" } };
export const fieldLabel = (key, target) => TARGET_LABELS[target]?.[key] || FIELD_LABELS[key] || key;

const ITEM_ENUMS = { currency: CURRENCIES, type: TYPES, state: STATES, condition: CONDITIONS, availability: AVAILABILITY, role: ROLES, priority: PRIORITIES };
const ENUMS = {
  item: ITEM_ENUMS, wishlist: ITEM_ENUMS, profile: { section: PROFILE }, routine: { schedule_kind: SCHEDULES },
  service: { kind: SERVICE_KINDS, status: SERVICE_STATUSES },
  measure: { date_precision: DATE_PRECISION, unit: Object.fromEntries(MEASURE_UNITS.map((u) => [u, u])) },
};
/** The choices of a draft field that takes only known codes, else null. */
export const enumFor = (key, target) => ENUMS[target]?.[key] || null;

const ITEM_LISTS = { seasons: SEASONS, places: PLACES, areas: Object.fromEntries(AREAS.map((a) => [a, a])) };
const LISTS = { item: ITEM_LISTS, wishlist: ITEM_LISTS, look: { seasons: SEASONS } };
/** The choices of a draft field that takes several of them, else null. */
export const listFor = (key, target) => LISTS[target]?.[key] || null;
/** The text of a list field ⇄ the chosen values. */
export const linesOf = (text) => String(text || "").split("\n").map((line) => line.trim()).filter(Boolean);
/** Options of a several-choice field. A value outside the list stays visible, so it can be unticked. */
export function listOptions(key, codes, values) {
  const own = values.filter((v) => !codes[v]).map((v) => ({ value: v, label: key === "seasons" ? `${v} — нет в списке` : v }));
  return [...Object.entries(codes).map(([value, label]) => ({ value, label })), ...own];
}

// what can be added to a draft of each target: field → how it is edited
export const TARGET_FIELDS = {
  item: { name: "text", type: "text", state: "text", condition: "text", availability: "text", priority: "number", seasons: "lines", currency: "text", brand: "text", color: "text", size: "text", material: "text", role: "text", replace_when: "long", notes: "long", composition: "long", volume: "text", areas: "lines", purchase_price: "number", purchase_no: "number", links: "json" },
  routine: { name: "text", steps: "lines", schedule_kind: "text", every_n_days: "number", condition: "text", periodicity: "text", notes: "long" },
  profile: { section: "text", content: "long", entries: "lines" },
  guide: { title: "text", body_md: "long", tags: "lines", category: "text", item_name: "text" },
  measure: { name: "text", value: "number", measured_on: "text", date_precision: "text", unit: "text", note: "text" },
  target: { category: "text", spec: "text", target_qty: "number", note: "long" },
  service: { kind: "text", name: "text", url: "text", address: "text", price_note: "long", valid_until: "text", status: "text", notes: "long" },
  look: { title: "text", scenario: "long", seasons: "lines", weather: "text", notes: "long", items: "json" },
};
TARGET_FIELDS.wishlist = TARGET_FIELDS.item;
const LONG = ["content", "body_md", "notes", "composition", "wear_notes", "care_notes", "why_this", "usage_notes", "text", "scenario"];

export function fieldKind(key, value) {
  if (Array.isArray(value)) return value.every((v) => typeof v === "string") ? "lines" : "json";
  if (value !== null && typeof value === "object") return "json";
  if (typeof value === "number") return "number";
  return LONG.includes(key) || String(value ?? "").includes("\n") || String(value ?? "").length > 80 ? "long" : "text";
}

export function draftFields(payload) {
  return Object.entries(payload).map(([key, value]) => {
    const kind = fieldKind(key, value);
    if (kind === "lines") return { key, kind, text: value.join("\n") };
    if (kind === "json") return { key, kind, text: JSON.stringify(value, null, 2) };
    return { key, kind, text: value === null ? "" : String(value) };
  });
}

/** Draft fields that are lists of priced things. */
export const OFFERS = ["links", "analogs"];

/** The text of such a field → its rows; null when it is not a list of objects (half-typed JSON). */
export function offerRows(text) {
  try {
    const rows = JSON.parse(text);
    return Array.isArray(rows) && rows.every((r) => r && typeof r === "object" && !Array.isArray(r)) ? rows : null;
  } catch { return null; }
}

/** One value of one row changed; everything else in the field stays. An emptied value is removed. */
export function setOffer(text, index, key, value) {
  const rows = offerRows(text).map((row, i) => (i === index ? { ...row, [key]: value } : row));
  if (value === "") delete rows[index][key];
  return JSON.stringify(rows, null, 2);
}

/** Edited fields → {payload} or {error}. An emptied field is removed from the draft. */
export function payloadFromFields(fields) {
  const payload = {};
  for (const { key, kind, text } of fields) {
    if (!text.trim()) continue;
    if (kind === "lines") payload[key] = linesOf(text);
    else if (kind === "number") {
      const number = Number(text.replace(/\s/g, "").replace(",", "."));
      if (!Number.isFinite(number)) return { error: `${fieldLabel(key)}: только число` };
      payload[key] = number;
    } else if (kind === "json") {
      try { payload[key] = JSON.parse(text); } catch { return { error: `${fieldLabel(key)}: это не похоже на JSON` }; }
      for (const offer of OFFERS.includes(key) && offerRows(text) ? payload[key] : []) {
        if (typeof offer.price !== "string") continue;
        const price = parsePrice(offer.price);
        if (Number.isNaN(price)) return { error: `${fieldLabel(key)}: цена только числом, валюта выбирается рядом` };
        offer.price = price;
      }
    } else payload[key] = kind === "long" ? text : text.trim();
  }
  return { payload };
}

// where the raw text of a fragment belongs once it gets a target
const MAIN_TEXT = { guide: "body_md", profile: "content", item: "notes", wishlist: "notes", routine: "notes", look: "notes", measure: "note", target: "note", service: "notes" };

// The base has one table of things and one `state`. The targets "item" and "wishlist" of a draft say the same
// thing twice, so the editor asks once («Где она») and derives the target.
export const isThing = (target) => target === "item" || target === "wishlist";

/** Where the thing would be if committed now: a wishlist draft is on the wishlist unless rejected. */
export function draftState(target, fields) {
  const state = fields.find((f) => f.key === "state")?.text;
  if (target === "wishlist" && state !== "rejected") return "wishlist";
  return state || "owned";
}

/** The chosen place → {target, fields} of the draft. */
export function placeThing(target, fields, state) {
  return {
    target: state === "wishlist" || (state === "rejected" && target === "wishlist") ? "wishlist" : "item",
    fields: fields.some((f) => f.key === "state")
      ? fields.map((f) => (f.key === "state" ? { ...f, text: state } : f))
      : [...fields, { key: "state", kind: "text", text: state }],
  };
}

export function retargetFields(fields, target) {
  const key = MAIN_TEXT[target];
  if (!key || fields.some((f) => f.key === key)) return fields;
  return fields.map((f) => (f.key === "text" ? { ...f, key, kind: "long" } : f));
}

export function draftTitle(row) {
  const p = row.payload || {};
  const found = p.name || p.title || PROFILE[p.section] || p.section || p.category || p.text || Object.values(p).find((v) => typeof v === "string");
  const text = String(found || "без названия").replace(/\s+/g, " ");
  return text.length > 90 ? `${text.slice(0, 89)}…` : text;
}

export function showValue(value, key, target) {
  if (key === "verdict" && VERDICTS[value]) return VERDICTS[value];
  if (value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length)) return "—";
  const codes = target ? enumFor(key, target) || listFor(key, target) : null;
  if (Array.isArray(value)) return value.map((v) => (codes ? showValue(v, key, target) : showValue(v))).join(", ");
  if (codes?.[value]) return codes[value];
  if (typeof value === "object") {
    return Object.entries(value).filter(([, v]) => v !== null && v !== "").map(([k, v]) => `${fieldLabel(k)}: ${showValue(v, k)}`).join("; ") || "—";
  }
  return typeof value === "number" ? num(value) : String(value);
}

const COMMIT_ERRORS = {
  "bad type": "не выбран тип вещи", "name is empty": "нет названия", "bad section": "неизвестная секция профиля",
  "text too long": "текст не помещается в поле: сократи или запиши как гайд",
  "too many list entries": "слишком много строк в списке", "choose a type first": "не выбрано, куда записать",
  "purchase number is taken": "номер покупки уже занят",
  "purchase number is for the wishlist": "номер покупки даётся только вишлисту",
  "unknown measure type: add a unit to create it": "такого измерения нет: добавь поле «Единица»",
  "another value is already recorded for this date": "на эту дату уже записано другое значение",
  "price out of range": "цена вне допустимого", "value out of range": "значение вне допустимого",
  "bad value step": "слишком точное значение", "bad season": "незнакомый сезон", "bad url": "ссылка не похожа на ссылку",
  "guide text is empty": "у гайда нет текста", "empty entry in the formula": "в образе есть пустая строка",
  "the database refused the value": "значение не принимается", "bad role": "выбери роль из списка",
  "bad quantity": "нужно количество, от 1", "bad kind": "выбери вид услуги", "bad status": "выбери статус из списка",
  "bad schedule": "выбери расписание из списка", "empty step": "в рутине есть пустой шаг",
  "bad step": "шаг рутины записан не так", "bad date precision": "точность даты: точная или примерная",
};

/** Why a draft was not written, in words. Field errors come as "field: rule; field: rule". */
export function commitError(text) {
  if (COMMIT_ERRORS[text]) return COMMIT_ERRORS[text];
  const fields = [...String(text).matchAll(/(?:^|; )([a-z_]+)(?:\.[\w.]+)?: /g)].map((m) => `«${fieldLabel(m[1])}»`);
  return fields.length ? `проверь поле ${[...new Set(fields)].join(", ")}` : text;
}

/** The name of a wardrobe target as the overview shows it. */
export const targetLabel = (target) => (target.spec ? `${target.category}: ${target.spec}` : target.category);
/** The things of a target, at hand first, then those still to buy. */
export const targetThings = (target) => [...target.counted, ...target.buy];
/** The targets a thing counts towards (at hand or to buy), and those it can still be counted towards. */
export function targetsOfItem(targets, itemId) {
  const counts = (target) => targetThings(target).some((thing) => thing.id === itemId);
  return { in: targets.filter(counts), free: targets.filter((target) => !counts(target)) };
}
/** What can still be counted towards a target: things at hand and wishlist, not named there yet; owned first. */
export function targetCandidates(target, items) {
  const named = new Set(targetThings(target).map((thing) => thing.id));
  const order = { owned: 0, wishlist: 1 };
  return items.filter((item) => item.state in order && !named.has(item.id))
    .sort((a, b) => order[a.state] - order[b.state] || a.name.localeCompare(b.name, "ru"));
}

/** The plan by the parts of the Atelier, in the order of TYPES; a target without a part comes last. */
export function planSections(targets) {
  const sections = Object.entries(TYPES).map(([type, label]) => ({ type, label, targets: targets.filter((t) => t.type === type) }));
  sections.push({ type: "", label: "без раздела", targets: targets.filter((t) => !TYPES[t.type]) });
  return sections.filter((section) => section.targets.length);
}

/** The editor's fields of a target (null for a new one, then `type` is where it was added from). */
export function formFromTarget(target, type = "clothing") {
  const source = target || {};
  return {
    category: source.category || "", spec: source.spec || "", note: source.note || "",
    target_qty: target ? String(source.target_qty) : "1", type: target ? source.type || "" : type,
    links_note: source.attrs?.links_note || "",
  };
}

/** Form → POST body (new) or PATCH body with what changed (edit); {error} when it cannot be saved. */
export function targetPayload(form, target = null) {
  const category = form.category.trim();
  if (!category) return { error: "Нужно название" };
  const qty = parseCount(form.target_qty);
  if (!Number.isInteger(qty) || qty < 1 || qty > 1000) return { error: "Сколько нужно — целое число от 1 до 1000" };
  const full = { category, spec: form.spec.trim() || null, target_qty: qty, note: form.note.trim() || null, type: form.type || null };
  if (!target) return { body: full };
  full.links_note = (form.links_note || "").trim() || null;
  const current = { ...target, links_note: target.attrs?.links_note ?? null };
  const body = Object.fromEntries(Object.entries(full).filter(([key, value]) => value !== (current[key] ?? null)));
  return Object.keys(body).length ? { body } : { error: "Ничего не изменилось" };
}

// ── the wear log and a look for today ────────────────────────────────────────

const daysWord = (n) => `${n} ${plural(n, "день", "дня", "дней")}`;

/** The wear block of a card (`item.wears` from the server) → lines to show; an item never worn has one line. */
export function wearFacts(wears) {
  if (!wears || !wears.count) return ["ещё не надевала"];
  const ago = wears.days_since === 0 ? "сегодня" : wears.days_since === 1 ? "вчера" : `${daysWord(wears.days_since)} назад`;
  const rows = [`надевала ${wears.count} ${plural(wears.count, "раз", "раза", "раз")}`, `последний раз ${day(wears.last_worn_on)}, ${ago}`];
  if (known(wears.per_wear)) rows.push(`один выход ${wears.per_wear_approx ? "≈ " : ""}${money(wears.per_wear)}`);
  return rows;
}

export const wornToday = (wears, now = today()) => Boolean(wears && wears.last_worn_on === now);

// occasions offered as chips; a look matches when its own words name the occasion
export const OCCASIONS = ["город", "работа", "лес", "урбекс", "бар", "ресторан"];
export const WEATHERS = { cold: "холодно", cool: "прохладно", warm: "тепло", hot: "жарко", rain: "дождь" };   // obraz WEATHER codes
export const REST_DAYS = [0, 3, 7, 14, 30];

/** Filters of the random look → the query string of GET /looks/random; empty filters are left out. */
export function randomLookQuery({ scenario = "", season = "", weather = "", gap = null, temp = null } = {}) {
  const params = new URLSearchParams();
  if (scenario.trim()) params.set("scenario", scenario.trim());
  if (season) params.set("season", season);
  if (weather) params.set("weather", weather);
  if (typeof temp === "number" && Number.isFinite(temp)) params.set("temp", String(Math.round(temp)));
  if (gap !== null && gap !== undefined && gap !== "") params.set("gap", String(gap));
  const query = params.toString();
  return query ? `?${query}` : "";
}

/** Why there is no look, or why the offered one has not rested, in one line. */
export function randomLookNote(result) {
  if (!result) return "";
  if (!result.look) {
    if (!result.matching) return "Под эти фильтры образов нет. Убери фильтр или допиши сценарий образу.";
    return `Подходит ${result.matching}, но для всех нужно что-то докупить.`;
  }
  if (!result.rested) return `Все подходящие образы надевались за последние ${daysWord(result.gap)}: этот отдыхал дольше всех.`;
  return "";
}

// ── a thing being sold ───────────────────────────────────────────────────────

/** «4 500 ₽ · Авито» for a thing being sold, "" for any other. */
export function saleText(item) {
  if (item.state !== "owned" || item.condition !== "selling") return "";
  return [known(item.sale_price) ? money(item.sale_price, item.sale_currency) : "", item.sale_where].filter(Boolean).join(" · ");
}

// ── the season switch, kept between visits ───────────────────────────────────

export const SEASON_KEY = "atelier.season";

/** The switch as it was left; off when nothing was kept or the storage cannot be read. */
export function readSeasonOn(storage) {
  try { return storage?.getItem(SEASON_KEY) === "on"; } catch { return false; }
}

export function keepSeasonOn(storage, on) {
  try { storage?.setItem(SEASON_KEY, on ? "on" : "off"); } catch { /* private mode: the switch lives until a reload */ }
}

// ── the plan: what is missing first ──────────────────────────────────────────

export const isMet = (target) => target.have >= target.target_qty;

/** Open targets (still missing something) and done ones, each in the order they came. */
export function splitPlan(targets) {
  return { open: targets.filter((t) => !isMet(t)), done: targets.filter(isMet) };
}

/** «нет 2 из 3» for an open target, «есть 3 из 3» for a done one. */
export const shortageText = (target) => (isMet(target)
  ? `есть ${target.have} из ${target.target_qty}`
  : `нет ${target.target_qty - target.have} из ${target.target_qty}`);

/** A target's notes: her own note, then the import's note on its links (both editable in the target's editor). */
export const targetNotes = (target) => [target.note, target.attrs?.links_note].filter(Boolean);

// ── looks and routines made by hand ──────────────────────────────────────────

/** A formula entry in the editor: a thing of hers ({item_id}) or words ({free_text}); a purchase number is kept. */
function entryOf(entry) {
  if (entry.item) return { item_id: entry.item.id, free_text: entry.free_text || "" };
  return { purchase_no: entry.purchase_no ?? null, free_text: entry.free_text || "" };
}

export function formFromLook(look) {
  const source = look || { seasons: [], entries: [] };
  return {
    title: source.title || "", scenario: source.scenario || "", seasons: [...(source.seasons || [])],
    weather: source.weather || "", notes: source.notes || "", entries: (source.entries || []).map(entryOf),
  };
}

/** Form → body of POST /looks or PATCH /looks/{id} (the whole formula goes every time); {error} when not ready. */
export function lookPayload(form) {
  const title = form.title.trim();
  if (!title) return { error: "Нужно название" };
  const entries = [];
  for (const entry of form.entries) {
    const words = entry.free_text.trim() || null;
    if (entry.item_id) entries.push({ item_id: entry.item_id, free_text: words });
    else if (entry.purchase_no) entries.push({ purchase_no: entry.purchase_no, free_text: words });
    else if (words) entries.push({ free_text: words });
  }
  if (!entries.length) return { error: "Добавь в образ хотя бы одну вещь" };
  return {
    body: {
      title, scenario: form.scenario.trim() || null, seasons: form.seasons, weather: form.weather.trim() || null,
      notes: form.notes.trim() || null, entries,
    },
  };
}

export function formFromRoutine(routine) {
  const source = routine || {};
  return {
    name: source.name || "", schedule_kind: source.schedule_kind || "",
    every_n_days: source.every_n_days ? String(source.every_n_days) : "", condition: source.condition || "",
    periodicity: source.periodicity || "", notes: source.notes || "",
    steps: (source.steps || []).map((step) => ({ text: step.text || "", item_id: step.item_id ?? null })),
  };
}

/** Form → body of POST /routines or PATCH /routines/{id}; blank steps are dropped, the order is the list's. */
export function routinePayload(form) {
  const name = form.name.trim();
  if (!name) return { error: "Нужно название" };
  const steps = form.steps.filter((step) => step.text.trim()).map((step, index) => ({
    order: index + 1, text: step.text.trim(), ...(step.item_id ? { item_id: step.item_id } : {}),
  }));
  let every = null;
  if (form.schedule_kind === "every_n_days") {
    every = parseCount(form.every_n_days);
    if (!Number.isInteger(every)) return { error: "Через сколько дней — целое число" };
  }
  return {
    body: {
      name, steps, schedule_kind: form.schedule_kind || null, every_n_days: every,
      condition: form.condition.trim() || null, periodicity: form.periodicity.trim() || null, notes: form.notes.trim() || null,
    },
  };
}

// ── guides and services ──────────────────────────────────────────────────────

/** Guides by category, categories in alphabetical order, the uncategorised last. */
export function guideGroups(guides) {
  const names = [...new Set(guides.map((g) => g.category || ""))]
    .sort((a, b) => (a === "") - (b === "") || a.localeCompare(b, "ru"));
  return names.map((name) => ({ name: name || "Без категории", guides: guides.filter((g) => (g.category || "") === name) }));
}

const INLINE = /\*\*(.+?)\*\*|__(.+?)__|\*(.+?)\*|`(.+?)`|\[([^\]]+)\]\([^)]*\)/g;
/** Markdown marks inside a line are dropped: the text is shown as is, a link as its words. */
export const plainLine = (line) => line.replace(INLINE, (...m) => m.slice(1, 6).find((x) => x !== undefined));

/** A line → runs of plain text, bold where it was **bold**; links, code and italics become plain words. */
export const boldRuns = (line) => String(line || "").split(/(\*\*[^*]+\*\*|__[^_]+__)/).filter(Boolean)
  .map((part) => (/^(\*\*[^*]+\*\*|__[^_]+__)$/.test(part) ? { bold: true, text: plainLine(part.slice(2, -2)) } : { bold: false, text: plainLine(part) }));

/** A guide's markdown → blocks to draw as plain elements: {kind: "h" | "p" | "ul" | "ol" | "table", text | items |
 *  rows}. A table's rows are lists of cells, the first row is the head; each cell, item and paragraph also comes as
 *  `runs` (bold kept). No HTML is ever made from it. */
export function mdBlocks(markdown) {
  const blocks = [];
  let para = [];
  const flush = () => { if (para.length) blocks.push({ kind: "p", text: plainLine(para.join(" ")), runs: boldRuns(para.join(" ")) }); para = []; };
  for (const raw of String(markdown || "").split(/\r?\n/)) {
    const line = raw.trim();
    if (/^\|.*\|$/.test(line)) {
      flush();
      if (/^\|[\s:|-]+\|$/.test(line)) continue;                      // the |---|---| separator
      const cells = line.slice(1, -1).split("|").map((c) => c.trim());
      const last = blocks[blocks.length - 1];
      if (last && last.kind === "table") last.rows.push(cells.map(boldRuns));
      else blocks.push({ kind: "table", rows: [cells.map(boldRuns)] });
      continue;
    }
    const heading = /^#{1,6}\s+(.*)$/.exec(line);
    const bullet = /^[-*+•]\s+(.*)$/.exec(line);
    const numbered = /^\d+[.)]\s+(.*)$/.exec(line);
    if (!line || /^(-{3,}|\*{3,}|_{3,})$/.test(line)) { flush(); continue; }
    if (heading) { flush(); blocks.push({ kind: "h", text: plainLine(heading[1].replace(/\*\*/g, "")) }); continue; }
    const list = bullet ? "ul" : numbered ? "ol" : "";
    if (list) {
      flush();
      const last = blocks[blocks.length - 1];
      const source = (bullet || numbered)[1];
      const text = plainLine(source);
      if (last && last.kind === list) { last.items.push(text); last.runs.push(boldRuns(source)); }
      else blocks.push({ kind: list, items: [text], runs: [boldRuns(source)] });
      continue;
    }
    para.push(line.replace(/^>\s?/, ""));
  }
  flush();
  return blocks;
}

// ── similar things: a warning before a copy ──────────────────────────────────

/** «Боди чёрное (вишлист), Боди хаки» for a warning; a wanted thing says so. */
export const similarText = (items) => items.map((i) => (i.state === "wishlist" ? `${i.name} (вишлист)` : i.name)).join(", ");

/** The query of GET /items/similar for what the form is about to add; "" when there is no name to compare. */
export function similarQuery(form) {
  const name = String(form.name || "").trim();
  if (!name) return "";
  const params = new URLSearchParams({ name });
  if (form.type) params.set("type", form.type);
  if (String(form.color || "").trim()) params.set("color", form.color.trim());
  return `?${params.toString()}`;
}

// ── today: the look's slots, the weather, the care calendar ──────────────────

// a thing of a look stands in one slot; any owned thing of the same slot can take its place
const SLOT_WORDS = [
  // thermal underwear: the leggings go under the trousers; the long-sleeved top is either a base of its own or sits
  // under something that covers the arms, never under a tank (see lookLines)
  ["под низ", /термо.*(леггинс|штан|кальсон|низ)|(леггинс|штан|кальсон).*термо/],
  ["база", /термо/],
  ["слой", /куртк|косух|бомбер|пальт|софтшелл|дублен|ветровк|джинсовк|парк[аи]|плащ|шуб|пуховик|жакет|пиджак/],
  ["низ", /карго|джинс|юбк|шорт|брюк|штан|леггинс|лосин/],
  ["ноги", /колгот|чулк|гольф|носк/],
  // the one fitted thing next to the body (a tank, a body, a sports top) and what goes over it (a shirt, a hoodie) differ:
  // two bases in a look are a choice, a shirt over a tank is a layer
  ["база", /майк|боди|футболк|водолазк|(^|[^а-я])топ([^а-я]|$)/],
  ["верх", /рубашк|худи|свитер|свитшот|кофт|лонгслив|сетк/],
];

/** The slot of a thing in a look: «база», «верх», «низ», «слой», «ноги», «обувь», «украшение», «аксессуар», or "" (not
 * swapped). */
export function slotOf(item) {
  if (!item) return "";
  if (item.type === "shoes") return "обувь";
  if (item.type === "jewelry") return "украшение";
  if (item.type === "accessory") return "аксессуар";
  if (item.type !== "clothing") return "";
  const name = fold(item.name);
  const found = SLOT_WORDS.find(([, words]) => words.test(name));
  return found ? found[0] : "";
}

const THERMO = /термо/;
// what covers the arms over a thermal top: then the top goes under it unseen, and no tank goes over it
const SLEEVES = /худи|свитер|свитшот|водолазк|лонгслив|кофт/;
const SHORT_SLEEVES = /футболк|майк|топ/;            // «Футболка-водолазка» has a high neck but bare arms
const coversArms = (name) => SLEEVES.test(name) && !SHORT_SLEEVES.test(name) && !/сетк|полупрозрач/.test(name);

// her own words on how a thing is worn decide where it may stand in: «только нижним слоем», «носить под расстёгнутой
// рубашкой» need something over it; «только поверх слоя», «не на голый лифчик» need a base under it; «только под слоем,
// который закрывает грудь» never stands in by itself
const HIDDEN_ONLY = /закрывает грудь/;
const UNDER_ONLY = /только нижним слоем|только под слоем|без слоя сверху|носить под расстегнут/;
const OVER_ONLY = /только поверх|не на голый|носить поверх рубашки или боди/;
export function layerRule(thing) {
  const words = fold(thing?.wear_notes);
  if (HIDDEN_ONLY.test(words)) return "hidden";
  if (UNDER_ONLY.test(words)) return "under";
  if (OVER_ONLY.test(words)) return "over";
  return "";
}
const thermoTop = (thing) => thing?.type === "clothing" && THERMO.test(fold(thing.name)) && slotOf(thing) === "база";

/** Owned and worn now: not in repair, not being sold, not a keepsake. */
export const atHand = (item) => item.state === "owned" && (!item.condition || item.condition === "in_use");

/** What a thing is, by its first noun: «Кожаные перчатки…» and «Перчатки без пальцев…» are both «перча». */
export function thingKind(item) {
  const words = fold(item?.name).split(/[\s,()«»:]+/).filter(Boolean);
  return (words.find((w) => !/(ые|ый|ая|ое|ий|ой|яя|ее|ие)$/.test(w)) || words[0] || "").slice(0, 5);
}

/** The things that can stand in for `item` today, the thing itself first when it is at hand. */
export function swapOptions(item, items) {
  const slot = slotOf(item);
  const own = atHand(item) ? [item] : [];
  if (!slot) return own;
  // a belt stands in only for a belt, gloves for gloves: jewellery and accessories share a slot by their first noun
  // («Кожаные перчатки…» and «Перчатки без пальцев…» are both gloves: words like «кожаные», «бордовый» are skipped)
  const kind = thingKind;
  const narrow = slot === "аксессуар" || slot === "украшение";
  const thermo = THERMO.test(fold(item.name));   // thermal stands in for thermal only
  const others = items.filter((i) => i.id !== item.id && atHand(i) && slotOf(i) === slot && (!narrow || kind(i) === kind(item))
    && THERMO.test(fold(i.name)) === thermo)
    .sort((a, b) => a.name.localeCompare(b.name, "ru"));
  return [...own, ...others];
}

// Two things of one of these slots in a look are a choice, not worn together: «майка или спортивный топ», «софтшелл или
// хаки бомбер», «карго или мом-джинсы», two pairs of shoes. What goes over the base and legwear do layer (a shirt open
// over a tank, fishnets over tights).
const CHOICE_SLOTS = new Set(["база", "слой", "низ", "обувь"]);

// A day of climbing, dirt or smoke: a thing that may tear or needs hand washing is not put in there as a stand-in
const ROUGH_DAY = /урбекс|заброш|лес|шашлык|поход|(^|[^а-я])дач|костр|спортзал|трениров/;
const DELICATE = /руками|деликатн|как лифчик|кружев|шелк|капрон|на вечер|в бар/;

/** A look for a rough day (urbex, the forest, a barbecue): judged by its title, scenario and notes. */
export const roughLook = (look) => ROUGH_DAY.test(fold([look?.title, look?.scenario, look?.notes].filter(Boolean).join(" ")));

/** A thing that is too fine for a rough day, by her own words on how to wear and wash it. */
export const delicate = (item) => DELICATE.test(fold([item?.wear_notes, item?.care_notes, item?.composition].filter(Boolean).join(" ")));

// ── weather → what to wear (her rules, 21 Dec) ───────────────────────────────
// By temperature, one rule each; `layer` names the outer layer it takes, `shirt` asks for a shirt open over the base.
export const WEATHER_RULES = [
  { title: "ниже −10", below: -10, layer: /дубл/, shirt: false, thermo: true,
    lines: [["Сверху", "дублёнка"], ["Под низ", "термолеггинсы под брюки, термокофта под водолазку или свитер"], ["Обувь", "зимние ботинки"],
      ["Ещё", "тёплые перчатки, шапка, шарф"]] },
  { title: "от −10 до −3", below: -3, layer: /косух|first|пальт/, shirt: false, thermo: true,
    lines: [["Сверху", "First нараспашку или пальто с ремнём"],
      ["Под низ", "термолеггинсы под карго; термокофта под худи или свитер, или сама вместо майки, но не под майку"],
      ["Обувь", "New Rock или зимние ботинки"], ["Ещё", "тёплые перчатки, шапка"]] },
  { title: "от −3 до +5", below: 5, layer: /косух|first|пальт|кожан/, shirt: false,
    lines: [["Сверху", "First, пальто или кожаная оверсайз"], ["Под низ", "свитшот или худи"], ["Обувь", "New Rock"],
      ["Ещё", "тонкие перчатки"]] },
  { title: "от +5 до +12", below: 12, layer: /софтшелл|кожан|джинсовк|бомбер/, shirt: true,
    lines: [["Сверху", "софтшелл, кожаная оверсайз, джинсовка или бомбер"], ["Под низ", "майка или боди, сверху рубашка нараспашку"],
      ["Обувь", "New Rock"]] },
  { title: "от +12 до +20", below: 20, layer: null, shirt: true,
    lines: [["Сверху", "рубашка или джинсовка нараспашку"], ["Под низ", "майка, боди или топ"], ["Обувь", "New Rock или берцы"]] },
  { title: "выше +20", below: Infinity, layer: null, shirt: false,
    lines: [["Низ", "шорты карго или юбка"], ["Верх", "майка, от солнца рубашка нараспашку"],
      ["Обувь", "летние кроссовки или сандалии из вишлиста; пока их нет — кроссовки для зала, в New Rock жарко"]] },
];
const HEAVY_RAIN = [63, 65, 81, 82, 95, 96, 99];
// what gets wet, by name and by her notes; leather and New Rock never do
const SOAKS = /джинсовк|флис|бомбер|замш/;
export const WET_RULES = {
  rain: { title: "дождь", avoid: SOAKS, lines: [["Сверху", "кожа или софтшелл"], ["Обувь", "New Rock, Ranger или зимние ботинки"],
    ["Не брать", "джинсовку, флиску, бомбер и нежное"]] },
  downpour: { title: "ливень", avoid: new RegExp(`${SOAKS.source}|софтшелл`), lines: [["Сверху", "только кожа"],
    ["Обувь", "New Rock, Ranger или зимние ботинки"], ["Не брать", "джинсовку, софтшелл, флиску, бомбер и нежное"]] },
  slush: { title: "мокрый снег", avoid: new RegExp(`${SOAKS.source}|дубл`), lines: [["Обувь", "зимние ботинки или New Rock"],
    ["Низ", "на манжете или заправить в ботинки"], ["Не брать", "дублёнку, джинсовку, флиску и нежное"]] },
};
const DRY_FIRST = /кож|косух|first/;

/** The weather of today → {rule, wet}: the temperature rule and the rain or slush rule, if any. null without weather. */
export function weatherRule(weather) {
  if (!weather || weather.error || typeof weather.temp !== "number") return null;
  const rule = WEATHER_RULES.find((r) => weather.temp < r.below) || WEATHER_RULES[WEATHER_RULES.length - 1];
  let wet = null;
  if (weather.kind === "rain") wet = HEAVY_RAIN.includes(weather.code) ? WET_RULES.downpour : WET_RULES.rain;
  else if (weather.kind === "snow" && weather.temp >= -1) wet = WET_RULES.slush;
  return { rule, wet };
}

/** A look's lines for today: each named thing with what stands in for it (`options`, the chosen one at `pick`). Things
 * of a choice slot become one line, the look's own alternatives first (`alternatives`, `merged`). */
export function lookLines(look, items, picks = {}, weather = null) {
  const byId = new Map(items.map((i) => [i.id, i]));
  const lines = [];
  const bySlot = new Map();
  // a thermal top under a hoodie or a sweater is a layer of its own; without one it is a base, so a tank and the
  // thermal top in one look are one or the other, never one over the other
  const armsCovered = look.entries.some((e) => e.item && !THERMO.test(fold(e.item.name)) && coversArms(fold(e.item.name)));
  // and with a thermal top in the look no tank, top or tee is put out as a base at all: the thermal top is the base
  const thermoBase = !armsCovered && look.entries.some((e) => e.item && thermoTop(byId.get(e.item.id) || e.item));
  look.entries.forEach((entry, index) => {
    const original = entry.item ? byId.get(entry.item.id) || entry.item : null;
    if (!original) {
      lines.push({ key: index, slot: "", original: null, alternatives: [], text: entry.free_text || "", missing: !entry.free_text });
      return;
    }
    const slot = thermoTop(original) && armsCovered ? "под верх" : slotOf(original);
    if (thermoBase && slot === "база" && !thermoTop(original)) return;
    // two shirts are a choice too («хаки или чёрная рубашка»); a shirt under a sweatshirt is a layer
    const group = CHOICE_SLOTS.has(slot) ? slot : slot === "верх" ? `верх:${thingKind(original)}` : "";
    const same = group ? bySlot.get(group) : null;
    if (same) { same.alternatives.push(original); return; }
    const line = { key: index, slot, original, alternatives: [], text: "" };
    if (group) bySlot.set(group, line);
    lines.push(line);
  });
  const rough = roughLook(look);
  const out = rough ? ["city", "outdoor"] : ["city"];
  const wet = weather?.wet || null;
  const soaks = (thing) => Boolean(wet && thing.type === "clothing" && (wet.avoid.test(fold(thing.name)) || delicate(thing)));
  // a stand-in is worn where the look goes: not a home or gym thing, nothing fine on a rough day, nothing that gets wet
  // in the rain; unmarked goes anywhere
  const over = lines.some((l) => l.slot === "верх" || l.slot === "слой");
  const base = lines.some((l) => l.slot === "база");
  const layered = (thing) => {
    const rule = layerRule(thing);
    return !rule || (rule === "under" && over) || (rule === "over" && base);
  };
  const fits = (thing) => (!placesOf(thing).length || placesOf(thing).some((p) => out.includes(p)))
    && !(rough && delicate(thing)) && !soaks(thing);
  // a stand-in also keeps her layering words; a thing the look itself names is worn as the look says
  const standsIn = (thing) => fits(thing) && layered(thing);
  const dryFirst = (list) => (wet ? [...list].sort((a, b) => Number(DRY_FIRST.test(fold(b.name))) - Number(DRY_FIRST.test(fold(a.name)))) : list);
  const rule = weather?.rule || null;
  // what the weather adds to a look that lacks it: the outer layer of the rule, a shirt open over the base
  const atHandOf = (slot, words) => dryFirst(items.filter((i) => atHand(i) && fits(i) && slotOf(i) === slot && words.test(fold(i.name)))
    .sort((a, b) => a.name.localeCompare(b.name, "ru")));
  const has = (slot) => lines.some((l) => l.slot === slot);
  const added = [];
  if (rule?.layer && !has("слой")) added.push({ key: "w-слой", slot: "слой", words: rule.layer });
  if (rule?.shirt && has("база") && !has("верх")) added.push({ key: "w-верх", slot: "верх", words: /рубашк/ });
  // in the cold the thermal leggings go under trousers (not under a skirt or shorts, where tights do the job)
  const trousers = lines.some((l) => l.slot === "низ" && !/юбк|шорт/.test(fold(l.original?.name)));
  if (rule?.thermo && trousers && !has("под низ")) added.push({ key: "w-термо", slot: "под низ", words: THERMO });
  return lines.map((line) => {
    if (!line.original) return { ...line, options: [], shown: null, merged: false };
    const own = [line.original, ...line.alternatives];
    const options = own.filter((thing) => atHand(thing) && fits(thing));
    for (const thing of own) {
      for (const other of swapOptions(thing, items)) if (standsIn(other) && !options.some((o) => o.id === other.id)) options.push(other);
    }
    let ordered = [...options.filter((o) => own.includes(o)), ...dryFirst(options.filter((o) => !own.includes(o)))];
    // the cold asks for its own outer layer (First or the coat at −6): a look's lighter jacket gives way, but not on a
    // rough day, where the look itself says what goes (no leather at a fire)
    let byWeather = false;
    if (line.slot === "слой" && rule?.layer && !rough && !ordered.some((o) => rule.layer.test(fold(o.name)) && own.includes(o))) {
      const warm = atHandOf("слой", rule.layer);
      if (warm.length) { ordered = [...warm, ...ordered.filter((o) => !warm.includes(o))]; byWeather = true; }
    }
    const shown = ordered.length ? ordered[(picks[line.key] || 0) % ordered.length] : null;
    return { ...line, options: ordered, shown, missing: !shown, merged: line.alternatives.length > 0,
      swapped: Boolean(shown && !own.some((o) => o.id === shown.id)),
      wetNote: Boolean(shown && wet && soaks(line.original)),
      weatherNote: Boolean(byWeather && shown && rule.layer.test(fold(shown.name))) };
  }).concat(added.map(({ key, slot, words }) => {
    const options = atHandOf(slot, words);
    const shown = options.length ? options[(picks[key] || 0) % options.length] : null;
    return shown ? { key, slot, original: null, alternatives: [], text: "", options, shown, missing: false, merged: false,
      swapped: false, added: true } : null;
  }).filter(Boolean));
}

// mirrors pg_obraz_wear_repo.WEATHER: the words a look's text is matched against
const WEATHER_WORDS = {
  cold: ["холод", "мороз", "зим"], cool: ["прохлад", "межсезон", "ветр", "ветер"], warm: ["тепл"],
  hot: ["жар", "зной", "пекл"], rain: ["дожд", "ливн", "сыро", "слякот"],
};

/** The weather of /api/weather → a weather code of the looks; "" when it is unknown. */
export function weatherCode(weather) {
  if (!weather || weather.error || typeof weather.temp !== "number") return "";
  if (weather.kind === "rain") return "rain";
  if (weather.temp <= 0) return "cold";
  if (weather.temp <= 12) return "cool";
  return weather.temp <= 24 ? "warm" : "hot";
}

/** Whether a look's own words name the occasion: «урбекс» finds «Урбекс», «бар» finds «Панк-бар». */
export function namesOccasion(look, occasion) {
  const words = fold(occasion).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = fold([look.title, look.scenario, look.notes].filter(Boolean).join(" "));
  return words.every((w) => text.includes(w.length > 4 ? w.slice(0, w.length - 2) : w));
}

/** Looks that fit the occasion, the season and the weather, as the server matches them; with none for the weather,
 *  those of the season. An occasion is never dropped: with no look for it the list is empty. */
/** A look's degrees from its own weather words (mirrors pg_obraz_wear_repo.temp_range): «от 0 до -5» → [-5, 0],
 * «-10 и ниже» → [-99, -10], one figure alone → three degrees around it; null when it names none. */
export function tempRange(text) {
  const t = fold(text).replace(/[−–]/g, "-");
  const nums = [...t.matchAll(/([+-]?)\s*(\d{1,2})(?!\d)/g)].map((m) => Number(`${m[1]}${m[2]}`));
  if (!nums.length) return null;
  if (nums.length >= 2) return [Math.min(nums[0], nums[1]), Math.max(nums[0], nums[1])];
  if (/ниже|меньше/.test(t)) return [-99, nums[0]];
  if (/выше|больше/.test(t)) return [nums[0], 99];
  return [nums[0] - 3, nums[0] + 3];
}
const fitsTemp = (look, temp) => {
  const range = tempRange(look.weather);
  return typeof temp === "number" && range !== null && range[0] - 1 <= temp && temp <= range[1] + 1;
};

export function fittingLooks(looks, { season = "", weather = "", scenario = "", temp = null } = {}) {
  const bySeason = looks.filter((l) => (!season || !l.seasons?.length || l.seasons.includes(season)) && namesOccasion(l, scenario));
  if (!weather) return bySeason;
  const words = WEATHER_WORDS[weather] || [];
  const byWeather = bySeason.filter((l) => {
    const text = fold([l.weather, l.scenario, l.notes].filter(Boolean).join(" "));
    return words.some((w) => text.includes(w)) || fitsTemp(l, temp);
  });
  return byWeather.length ? byWeather : bySeason;
}

/** A day as a number counted from a Monday: the care calendar repeats the same way every week. */
const EPOCH_MONDAY = Date.UTC(2026, 0, 5);
export function dayNumber(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return Math.round((Date.UTC(y, m - 1, d) - EPOCH_MONDAY) / 86400000);
}
export const WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
export const weekdayOf = (iso) => ((dayNumber(iso) % 7) + 7) % 7;      // 0 is Monday
export function addDays(iso, n) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

const DAYTIME = /в течение дня|днём|днем|каждый день|ежедневно/;
export const CARE_WEEKDAY = 6;          // a weekly routine falls on Sunday, a monthly one on the first Sunday

/** The part of the day a routine belongs to: «утро», «день», «вечер» for daily ones, «по графику» for the rest. */
export function carePart(routine) {
  if (routine.schedule_kind === "daily_am") return "утро";
  if (routine.schedule_kind === "daily_pm") return "вечер";
  if (!routine.schedule_kind && DAYTIME.test(fold(`${routine.periodicity || ""} ${routine.name}`))) return "день";
  return "по графику";
}

/** Whether a routine is to be done on the day: daily ones always, every N days on a fixed rhythm, weekly on Sunday,
 *  monthly on the first Sunday; rare ones and those without a schedule never land on the calendar. */
export function routineDue(routine, iso) {
  const kind = routine.schedule_kind;
  if (kind === "daily_am" || kind === "daily_pm") return true;
  if (!kind) return carePart(routine) === "день";
  if (kind === "every_n_days") {
    const n = Math.max(1, routine.every_n_days || 2);
    return (((dayNumber(iso) - (routine.id % n)) % n) + n) % n === 0;
  }
  if (kind === "weekly") return weekdayOf(iso) === CARE_WEEKDAY;
  if (kind === "monthly") return weekdayOf(iso) === CARE_WEEKDAY && Number(iso.slice(8, 10)) <= 7;
  return false;
}

// the routine of her period days: it never falls on a day by itself, the «месячные» switch on «Сегодня» turns it on
// (`attrs.on_since`, the day it was turned on), until a cycle calendar does it
const PERIOD = /месячн/;
export const periodRoutine = (routines) => routines.find((r) => r.schedule_kind === "rare" && PERIOD.test(fold(r.name))) || null;
export const periodOn = (routine, iso) => Boolean(routine?.attrs?.on_since && (!iso || routine.attrs.on_since <= iso));
const STEP_PART = /^(утро|утром|день|днём|днем|вечер|вечером|на ночь|ночь)\s*:\s*/i;
const PART_OF = { утро: "утро", утром: "утро", день: "день", днём: "день", днем: "день", вечер: "вечер", вечером: "вечер", "на ночь": "вечер", ночь: "вечер" };

/** The period routine split into the parts of the day by its steps' «Утро:», «День:», «Вечер:», «На ночь:»; a step
 * without one goes to the day. Each part is the same routine with its own steps, so ticks keep their step numbers. */
export function periodParts(routine) {
  const byPart = new Map();
  routine.steps.forEach((step, index) => {
    const found = String(step.text || "").match(STEP_PART);
    const part = found ? PART_OF[found[1].toLowerCase()] : "день";
    const rest = found ? step.text.slice(found[0].length) : step.text;
    const text = found && /ноч/.test(found[1].toLowerCase()) ? `На ночь: ${rest}` : rest;
    if (!byPart.has(part)) byPart.set(part, []);
    byPart.get(part).push({ ...step, order: step.order ?? index + 1, text });
  });
  return [...byPart].map(([part, steps]) => ({ part, routine: { ...routine, steps } }));
}

const PARTS = ["утро", "день", "вечер", "по графику"];
/** The day's care: routines due that day, grouped by part of the day in order; on a period day (the switch on since
 * then) the period steps join their parts. */
export function careDay(routines, iso) {
  const due = routines.filter((r) => routineDue(r, iso));
  const period = periodRoutine(routines);
  const extra = periodOn(period, iso) ? periodParts(period) : [];
  return PARTS.map((part) => ({ part, routines: [...due.filter((r) => carePart(r) === part),
    ...extra.filter((p) => p.part === part).map((p) => p.routine)] })).filter((g) => g.routines.length);
}

/** How a day went: steps that were due (a step «по ситуации» is never a miss) and how many of them are ticked. */
export function careTally(routines, iso, marked) {
  let due = 0; let made = 0;
  for (const group of careDay(routines, iso)) {
    for (const routine of group.routines) {
      routine.steps.forEach((step, index) => {
        const done = marked(routine.id, step.order ?? index + 1);
        if (!situational(step)) { due += 1; if (done) made += 1; }
      });
    }
  }
  return { due, made };
}

/** Seven days from `iso`: what beyond the daily routines falls on each. */
export function careWeek(routines, iso) {
  return Array.from({ length: 7 }, (_, n) => {
    const date = addDays(iso, n);
    return { date, weekday: WEEKDAYS[weekdayOf(date)], day: Number(date.slice(8, 10)),
      routines: routines.filter((r) => carePart(r) === "по графику" && routineDue(r, date)) };
  });
}

// a step done only when its moment comes («выходишь на улицу», «в обильные дни», «когда руки сохнут»): not a miss when
// left unticked
const SITUATIONAL = /(^|[^а-я])(если|когда|выходишь|по ситуации|при необходимости|в обильные|по желанию)([^а-я]|$)/;
export const situational = (step) => SITUATIONAL.test(fold(step?.text));

/** Rare routines and those without a rhythm: listed apart, they never land on a day. */
export const offCalendar = (routines) => routines.filter((r) => (r.schedule_kind === "rare" && !PERIOD.test(fold(r.name)))
  || (!r.schedule_kind && carePart(r) !== "день"));

// ── navigation: four sections, each with its pages ───────────────────────────

export const SECTIONS = [
  { code: "today", href: "#/", title: "Сегодня", icon: "today", pages: [["today", "#/", "Сегодня"]] },
  { code: "wardrobe", href: "#/items", title: "Гардероб", icon: "items", pages: [["items", "#/items", "Вещи"], ["looks", "#/looks", "Образы"]] },
  { code: "buy", href: "#/wishlist", title: "Купить", icon: "buy", pages: [["wishlist", "#/wishlist", "Что купить"]] },
  { code: "me", href: "#/me", title: "Я", icon: "profile",
    pages: [["profile", "#/profile", "Профиль"], ["measurements", "#/measurements", "Мерки"], ["routines", "#/routines", "Рутины"], ["summary", "#/summary", "Сводка"], ["guides", "#/guides", "Гайды"]] },
];
// pages that open from another page and belong to its section
const EXTRA_PAGES = { me: "me" };
export const SCREENS = [...SECTIONS.flatMap((s) => s.pages.map(([code]) => code)), ...Object.keys(EXTRA_PAGES)];
// old addresses from before the four sections keep working
export const OLD_SCREENS = { overview: "today", plan: "wishlist" };

/** The section a screen belongs to. */
export function sectionOf(screen) {
  return SECTIONS.find((s) => s.pages.some(([code]) => code === screen))?.code || EXTRA_PAGES[screen] || "today";
}
export const pagesOf = (section) => SECTIONS.find((s) => s.code === section)?.pages || [];

const CAPSULE_TYPES = ["clothing", "shoes", "accessory", "jewelry"];
/** What to buy next: a capsule wish an unmet plan point waits for, then any capsule wish; within each, the server's order
 *  (priority, then the plan's waits, then the purchase number). Returns {item, target} or null. */
export function nextBuy(summary) {
  const open = (summary.targets || []).filter((t) => t.have < t.target_qty);
  const targetOf = new Map();
  for (const t of open) for (const b of t.buy || []) if (!targetOf.has(b.id)) targetOf.set(b.id, t);
  const wishes = (summary.missing?.wishlist || []).filter((i) => CAPSULE_TYPES.includes(i.type));
  // what she marked urgent goes first, then what the plan waits for
  const urgent = wishes.filter((i) => i.priority === 1).sort(wishlistOrder);
  const item = urgent.find((i) => targetOf.has(i.id)) || urgent[0] || wishes.find((i) => targetOf.has(i.id)) || wishes[0];
  return item ? { item, target: targetOf.get(item.id) || null } : null;
}


/** The wishlist laid out by the plan: each unmet point with the wishes it waits for, then the wishes no point waits for.
 *  Points whose wishes come first in the wishlist's own order lead; points with nothing wished follow (unless `filtered`,
 *  then they are left out). `wishes` are already sorted. */
export function wishGroups(wishes, targets, { filtered = false } = {}) {
  const open = targets.filter((t) => t.have < t.target_qty);
  const rank = new Map(wishes.map((w, i) => [w.id, i]));
  const claimed = new Set();
  const groups = open.map((target) => {
    const own = (target.buy || []).map((b) => b.id).filter((id) => rank.has(id) && !claimed.has(id));
    own.forEach((id) => claimed.add(id));
    return { target, wishes: own.sort((a, b) => rank.get(a) - rank.get(b)).map((id) => wishes[rank.get(id)]) };
  });
  const first = (g) => (g.wishes.length ? rank.get(g.wishes[0].id) : Infinity);
  return {
    groups: groups.filter((g) => g.wishes.length || !filtered).sort((a, b) => first(a) - first(b)),
    rest: wishes.filter((w) => !claimed.has(w.id)),
  };
}
