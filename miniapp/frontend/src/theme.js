// Theme: fonts and the type scale. Colours come from tokens.js, the sky from sky/.

export const H = "'Playfair Display', Georgia, serif";

export const B = "'Literata', Georgia, serif";

export const FONT_MONO = "'JetBrains Mono', 'SF Mono', ui-monospace, Menlo, Monaco, monospace";

// wave8.20: глобальный масштаб шрифтов и иконок для читаемости на мобильном.
// Применяется ко всем inline fontSize и size={...} через `fs()`.
// wave8.23: 1.5 оказался слишком крупным (текст съезжал, нав-таб
// обрезался). Понизил до 1.2 — лёгкий но заметный bump.
const FS = 1.2;

// Literata is a serif: under 13 px it reads badly, so nothing that goes through fs() is smaller.
const MIN_FS = 13;

export const fs = (n) => Math.max(MIN_FS, Math.round(n * FS));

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
  h1:  { fontFamily: H, fontStyle: "normal", fontWeight: 600, fontSize: fs(18), lineHeight: 1.15, letterSpacing: "-0.2px" },
  h2:  { fontFamily: H, fontStyle: "normal", fontWeight: 600, fontSize: fs(15), lineHeight: 1.2, letterSpacing: "-0.1px" },
  sub: { fontFamily: H, fontStyle: "normal", fontWeight: 600, fontSize: fs(15), lineHeight: 1.2 },
  h3:  { fontFamily: B, fontWeight: 600, fontSize: fs(11), textTransform: "uppercase", letterSpacing: "0.4px" },
  num: { fontFamily: H, fontWeight: 500 },
  body: { fontFamily: B, fontWeight: 400, fontSize: fs(13), lineHeight: 1.5 },
  caption: { fontFamily: B, fontWeight: 400, fontSize: fs(11), lineHeight: 1.35 },
};
