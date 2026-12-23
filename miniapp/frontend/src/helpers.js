// Pure helpers shared by the screens.
import DOMPurify from "dompurify";

// wave8: трактовки таро хранятся в нормализованном HTML. Разрешённый
// allowlist — h3/b/i/p/br. Никаких атрибутов, классов, инлайн-стилей.
export function sanitizeHtml(raw) {
  if (!raw) return "";
  return DOMPurify.sanitize(String(raw), {
    ALLOWED_TAGS: ["h3", "b", "i", "p", "br"],
    ALLOWED_ATTR: [],
  });
}

export const plural = (n, one, few, many) => {
  const mod10 = n % 10, mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return few;
  return many;
};

const PRIO_WEIGHT = (p) => ({ "🔴": 0, "🟡": 1, "⚪": 2 }[p] ?? 3);

// wave8.45: группировка списков по категории. Продукты и Привычки всегда
// сверху, остальные — по алфавиту. Без категории — в самый конец.
const _CAT_PRIORITY = ["продукты", "привычки"];

const _catName = (full) => String(full || "").replace(/^\S+\s*/u, "").trim();

const _catWeight = (name) => {
  const i = _CAT_PRIORITY.indexOf(name.toLowerCase());
  return i >= 0 ? i : 100;
};

export function groupByField(items, field) {
  const m = new Map();
  for (const x of items) {
    const k = String(x[field] || "").trim();
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(x);
  }
  return [...m.entries()].sort(([a], [b]) => {
    if (!a && b) return 1;
    if (a && !b) return -1;
    return a.localeCompare(b, "ru");
  });
}

export function groupByCat(items) {
  const m = new Map();
  for (const x of items) {
    const k = _catName(x.catFull) || "";
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(x);
  }
  return [...m.entries()].sort(([a], [b]) => {
    if (!a && b) return 1;
    if (a && !b) return -1;
    const wa = _catWeight(a), wb = _catWeight(b);
    if (wa !== wb) return wa - wb;
    return a.localeCompare(b, "ru");
  });
}

const PRIO_NORM = {
  "Срочно": "🔴", "Важно": "🟡", "Можно потом": "⚪",
  "high": "🔴", "medium": "🟡", "low": "⚪",
};

export const normPrio = (p) => PRIO_NORM[p] || (p && p.startsWith("🔴") ? "🔴" : p && p.startsWith("🟡") ? "🟡" : p && p.startsWith("⚪") ? "⚪" : p);

// «2026-11-20» → «20 ноя». Уровень модуля: нужна и CushionScreen, и RitualDetail
// (раньше была локальной в CushionScreen → ReferenceError в RitualDetail).
export const fmtDate = (iso) => {
  if (!iso) return "";
  const [, m, d] = iso.split("-");
  const months = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
  return `${parseInt(d, 10)} ${months[parseInt(m, 10) - 1] || m}`;
};
