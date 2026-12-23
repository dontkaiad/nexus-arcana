// Form fields shared by every quick form.
import { B, fs } from "../theme.js";
import { Pill } from "./primitives.jsx";

export const PRIOS = ["🔴", "🟡", "⚪"];

// Светлый ли цвет (для выбора colorScheme нативных контролов). #rrggbb → яркость.
function _isLightColor(c) {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/i.exec(String(c || ""));
  if (!m) return false;
  const r = parseInt(m[1], 16), g = parseInt(m[2], 16), b = parseInt(m[3], 16);
  return (0.299 * r + 0.587 * g + 0.114 * b) > 140;
}

export function Input({ s, value, onChange, placeholder, type = "text", step, min, inputMode }) {
  // Нативные date/time на iOS/Telegram не наследуют color: значение
  // рисуется системным (в OS dark mode — бледным) → нечитаемо. Форсим цвет
  // через WebkitTextFillColor + colorScheme по теме (день=light, ночь=dark).
  const scheme = _isLightColor(s.text) ? "dark" : "light";
  return (
    <input
      type={type}
      step={step}
      min={min}
      inputMode={inputMode}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      style={{
        background: s.card,
        border: `1px solid ${s.brd}`,
        borderRadius: 10,
        padding: "10px 12px",
        color: s.text,
        WebkitTextFillColor: s.text,
        colorScheme: scheme,
        fontFamily: B,
        fontSize: fs(13),
        outline: "none",
        width: "100%",
      }}
    />
  );
}

export function Select({ s, value, onChange, options }) {
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
      {options.map((o) => (
        <Pill key={o} s={s} active={value === o} onClick={() => onChange(o)}>
          {o}
        </Pill>
      ))}
    </div>
  );
}

export function SubmitBtn({ s, onClick, disabled, label = "Сохранить" }) {
  return (
    <div
      onClick={disabled ? undefined : onClick}
      style={{
        textAlign: "center",
        padding: "12px",
        borderRadius: 12,
        background: s.acc,
        color: "#fff",
        fontSize: fs(14),
        fontWeight: 500,
        cursor: disabled ? "not-allowed" : "pointer",
        opacity: disabled ? 0.6 : 1,
        marginTop: 12,
      }}
    >
      {label}
    </div>
  );
}
