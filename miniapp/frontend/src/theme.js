// Theme: palette, fonts, sky and moon helpers.

// ═══════════════════════════════════════════════════════════════
// NEXUS × ARCANA — MINI APP v7
// Изменения vs v6:
//   #1 FAB меню: grid 2×4 с большими иконками
//   #2 Контраст pills поднят, tM осветлён, текст контрастнее
//   #3 Календарь дефолт=месяц. Фаза луны в хедере Nexus Cal неформально,
//       в Арканском Мой день — большим блоком
//   #4 FAB разделён Nexus/Arcana по составу действий
//   #5 Иконки → lucide-react (`npm i lucide-react`)
//   #6 Arcana: таб «Мой день», Клиент-досье как отдельный sheet (по v2)
//   #7 Шапка — PNG-аватарки из /public/nexus.png и /public/arcana.png
//   #8 Стекло — отложено до v8
// ═══════════════════════════════════════════════════════════════

export const lerp = (a, b, t) => a + (b - a) * t;

const lerpC = (c1, c2, t) => {
  const p = (c, i) => parseInt(c.replace("#", "").slice(i, i + 2), 16);
  return `#${[0, 2, 4]
    .map((i) => Math.round(lerp(p(c1, i), p(c2, i), t)).toString(16).padStart(2, "0"))
    .join("")}`;
};

export const getOrb = (progress, isSun) => {
  const t = isSun ? progress : 1 - progress;
  const a = Math.PI * 0.15 + t * Math.PI * 0.7;
  // wave5.6: коэффициент сужен c 0.58 до 0.42, чтобы луна/солнце не уезжали за край
  const x = (0.5 + 0.42 * Math.cos(a)) * 100;
  const y = (0.92 - 0.82 * Math.sin(a)) * 100;
  return { x: Math.max(8, Math.min(92, x)), y };
};

export function getSky(p) {
  let d, m, w, g, b, card, text, tS, tM, acc, brd, red, amber, good;
  red = lerpC("#bf5a4a", "#c45a5a", p);
  amber = lerpC("#b8822a", "#d4a458", p);
  good = lerpC("#6b8f71", "#5a9a78", p);
  if (p < 0.3) {
    const t = p / 0.3;
    d = lerpC("#4a7a78", "#3a6a72", t);
    m = lerpC("#5a8a7a", "#5a7a88", t);
    w = lerpC("#8ab4a0", "#c4a060", t);
    g = lerpC("#c4c898", "#d4884a", t);
    b = lerpC("#dce8dc", "#e8dcc8", t);
    // Nexus day: согласовано с CSS --nx-text (#1f4a3a)
    text = "#1f4a3a";
    tS = "#2d6a50";
    tM = "#4a7a62";
    acc = lerpC("#6b8f71", "#7a9068", t);
    brd = "rgba(160,154,142,0.35)";
    // wave8.0.1: glass — баланс между стеклом и читаемостью (0.28–0.34)
    card = `rgba(255,255,255,${(0.28 + t * 0.06).toFixed(2)})`;
    brd = "rgba(255,255,255,0.32)";
  } else if (p < 0.6) {
    const t = (p - 0.3) / 0.3;
    d = lerpC("#3a6a72", "#2a3a5a", t);
    m = lerpC("#5a7a88", "#3a4a6a", t);
    w = lerpC("#c4a060", "#c46040", t);
    g = lerpC("#d4884a", "#a04048", t);
    b = lerpC("#e8dcc8", "#2a2838", t);
    text = lerpC("#1f4a3a", "#d4ccc0", t);
    tS = lerpC("#2d6a50", "#b0a898", t);
    tM = lerpC("#4a7a62", "#807868", t);
    acc = lerpC("#7a9068", "#5a8a80", t);
    brd = `rgba(${Math.round(lerp(255, 60, t))},${Math.round(lerp(255, 65, t))},${Math.round(
      lerp(255, 80, t)
    )},${lerp(0.28, 0.42, t).toFixed(2)})`;
    // wave8.0.1: плавный переход от стеклянного (Nexus) к сумеречному (Arcana)
    card = `rgba(${Math.round(lerp(255, 22, t))},${Math.round(lerp(255, 27, t))},${Math.round(
      lerp(255, 40, t)
    )},${lerp(0.34, 0.62, t).toFixed(2)})`;
  } else {
    const t = (p - 0.6) / 0.4;
    d = lerpC("#2a3a5a", "#0a0e18", t);
    m = lerpC("#3a4a6a", "#101828", t);
    w = lerpC("#c46040", "#1a2240", t);
    g = lerpC("#a04048", "#2a1a3a", t);
    b = lerpC("#2a2838", "#0e1119", t);
    text = "#e0d8cc";
    tS = "#b0a898";
    tM = "#807868";
    acc = lerpC("#5a8a80", "#5a9a8a", t);
    brd = "rgba(90,95,110,0.42)";
    card = `rgba(22,27,40,${(0.62 + t * 0.16).toFixed(2)})`;
  }
  return { deep: d, mid: m, warm: w, glow: g, base: b, card, text, tS, tM, acc, brd, red, amber, good };
}

// Фаза луны
const MOON_GLYPHS = ["🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘"];

const MOON_NAMES = [
  "Новолуние",
  "Растущий серп",
  "Первая четверть",
  "Растущая луна",
  "Полнолуние",
  "Убывающая луна",
  "Последняя четверть",
  "Убывающий серп",
];

function moonPhase(dt = new Date()) {
  const knownNew = new Date(Date.UTC(2000, 0, 6, 18, 14)).getTime();
  const synodic = 29.530588853 * 86400000;
  const diff = dt.getTime() - knownNew;
  const frac = ((diff % synodic) + synodic) % synodic / synodic;
  const idx = Math.floor(frac * 8 + 0.5) % 8;
  const days = Math.round(frac * 29.53);
  const illum = Math.round((1 - Math.cos(frac * 2 * Math.PI)) * 50);
  return { idx, glyph: MOON_GLYPHS[idx], name: MOON_NAMES[idx], days, illum, frac };
}

export const H = "'Newsreader', 'Lora', Georgia, serif";

export const B = "'Manrope', -apple-system, 'SF Pro Text', system-ui, sans-serif";

export const FONT_MONO = "'JetBrains Mono', 'SF Mono', ui-monospace, Menlo, Monaco, monospace";

// wave8.20: глобальный масштаб шрифтов и иконок для читаемости на мобильном.
// Применяется ко всем inline fontSize и size={...} через `fs()`.
// wave8.23: 1.5 оказался слишком крупным (текст съезжал, нав-таб
// обрезался). Понизил до 1.2 — лёгкий но заметный bump.
const FS = 1.2;

export const fs = (n) => Math.round(n * FS);

// #60: единая типо-шкала. JS-зеркало токенов --t-* из newdesign.css —
// вся типографика Mini App (Nexus + Arcana) тянется отсюда, а не из
// ad-hoc fontSize/fontFamily по месту. Роли:
//   T.h1  — заголовок экрана / hero
//   T.h2  — заголовок карточки / детали сущности
//   T.sub — под-заголовок внутри карточки (группа полей), сериф без италика
//   T.h3  — капслок-микроподпись
//   T.num — серифные числа (суммы, метрики) — НЕ заголовок, размер по месту
//   T.body / T.caption — текст и вторичные подписи
// Раскрывается спредом: <div style={{ ...T.h2, color: s.text }}>.
export const T = {
  h1:  { fontFamily: H, fontStyle: "italic", fontWeight: 500, fontSize: fs(18), lineHeight: 1.15, letterSpacing: "-0.2px" },
  h2:  { fontFamily: H, fontStyle: "italic", fontWeight: 500, fontSize: fs(15), lineHeight: 1.2, letterSpacing: "-0.1px" },
  sub: { fontFamily: H, fontStyle: "normal", fontWeight: 500, fontSize: fs(15), lineHeight: 1.2 },
  h3:  { fontFamily: B, fontWeight: 600, fontSize: fs(11), textTransform: "uppercase", letterSpacing: "0.4px" },
  num: { fontFamily: H, fontWeight: 500 },
  body: { fontFamily: B, fontWeight: 400, fontSize: fs(13), lineHeight: 1.5 },
  caption: { fontFamily: B, fontWeight: 400, fontSize: fs(11), lineHeight: 1.35 },
};
