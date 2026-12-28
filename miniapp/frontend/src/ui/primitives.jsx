// Shared UI primitives: cards, pills, sheets, buttons.
import { useEffect, useRef } from "react";
import { OutOfScroll } from "./OutOfScroll.jsx";
import ErrorBoundary from "../components/ErrorBoundary.jsx";
import { useBackLayer } from "../shell/layers.js";
import { useSwipeDown } from "./swipe.js";
import { Check, Plus, RefreshCw, X } from "lucide-react";
import { T, fs } from "../theme.js";
import { normPrio } from "../helpers.js";

// ═══════════════════════════════════════════════════════════════
// CORE COMPONENTS
// ═══════════════════════════════════════════════════════════════

export const Glass = ({ s, children, style, accent, onClick }) => (
  <div
    className={`glass${accent ? " accent-l" : ""}${onClick ? " tap" : ""}`}
    onClick={onClick}
    style={accent ? { "--accent": accent, ...style } : style}
  >
    {children}
  </div>
);

export const Pill = ({ s, active, children, onClick }) => (
  <div className={`pill${active ? " active" : ""}`} onClick={onClick}>
    {children}
  </div>
);

// wave8.5: пилл-селект для форм вместо <Select> — крупный тапабельный UI.
// options: массив строк, либо {value,label}, либо {k,label}
export const PillSelect = ({ s, value, onChange, options }) => (
  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
    {(options || []).map((opt, i) => {
      const v = typeof opt === "string" ? opt : (opt.value ?? opt.k ?? opt.label);
      const label = typeof opt === "string" ? opt : (opt.label ?? opt.value ?? opt.k);
      return (
        <Pill key={i} s={s} active={value === v} onClick={() => onChange(v)}>
          {label}
        </Pill>
      );
    })}
  </div>
);

export const Bar = ({ s, pct, color }) => (
  <div className="bar">
    <div style={{ width: `${Math.min(Math.max(pct || 0, 0), 100)}%`, background: color }} />
  </div>
);

export const Metric = ({ s, v, sub, unit, accent, icon }) => (
  <div className="metric">
    <div className="v" style={accent ? { color: accent } : undefined}>
      {icon && <span style={{ marginRight: 4, display: "inline-flex", alignItems: "center", verticalAlign: "middle" }}>{icon}</span>}
      {v}{unit && <span className="u">{unit}</span>}
    </div>
    <div className="l">{sub}</div>
  </div>
);

export const Chk = ({ s, done, onClick }) => (
  <div className={`chk${done ? " done" : ""}`} onClick={onClick}>
    {done && <Check size={13} strokeWidth={3} />}
  </div>
);

export const PrioDot = ({ s, prio }) => {
  const p = normPrio(prio);
  const colors = { "🔴": "var(--nx-red)", "🟡": "var(--nx-amber)", "⚪": "var(--nx-text-mute)" };
  return <span className="prio-dot" style={{ background: colors[p] || "var(--nx-text-mute)" }} />;
};

export const SectionLabel = ({ s, children, meta, action }) => (
  <div className="section-h glass">
    <span>{children}</span>
    {meta && <span className="meta">{meta}</span>}
    {action && <span>{action}</span>}
  </div>
);

// the shape of what is coming instead of the word «Загружаю»
export const Skeleton = () => <section className="glass card skeleton" aria-busy="true"><i /><i /><i /></section>;

export const Empty = ({ s, text, chill, emoji, title }) => {
  if (chill || emoji || title) {
    // Wave 5 «чилл»-оформление: plaque/card вместо серого текста
    return (
      <Glass s={s} style={{ padding: "24px 14px", textAlign: "center" }}>
        {emoji && <div style={{ fontSize: fs(36), marginBottom: 6 }}>{emoji}</div>}
        {title && (
          <div style={{ ...T.h2, color: s.text }}>{title}</div>
        )}
        <div style={{ fontSize: fs(13), color: s.tM, marginTop: title ? 4 : 0 }}>{text}</div>
      </Glass>
    );
  }
  const isLoading = !text || /загруж/i.test(text);
  if (!isLoading) {
    return (
      <div
        className="glass"
        style={{
          textAlign: "center",
          padding: "18px 12px",
          color: s.tS,
          fontSize: fs(12),
          fontStyle: "italic",
        }}
      >
        {text}
      </div>
    );
  }
  return <Skeleton />;
};

export const ErrorBox = ({ s, error, refetch }) => (
  <div className="glass accent-l" style={{ "--accent": s.red, padding: "14px 16px" }}>
    <div style={{ fontFamily: "var(--f-display)", fontStyle: "italic", fontSize: 18, fontWeight: 500, color: s.red, marginBottom: 6 }}>
      Ошибка загрузки
    </div>
    <div style={{ fontSize: 13, opacity: 0.7, marginBottom: 12, wordBreak: "break-word" }}>
      {error?.message || "неизвестная ошибка"}
    </div>
    {refetch && (
      <div
        onClick={refetch}
        className="pill"
        style={{ display: "inline-flex", cursor: "pointer", fontWeight: 600 }}
      >
        <RefreshCw size={14} /> Повторить
      </div>
    )}
  </div>
);

export const FAB = ({ s, onClick }) => (
  <div
    className="column-right"
    onClick={onClick}
    style={{
      // wave5.4: fixed + safe-area-inset; wave8.7: glass-стиль с акцентной рамкой
      position: "fixed",
      bottom: "calc(env(safe-area-inset-bottom, 0px) + 84px)",
      right: 16,
      width: 56,
      height: 56,
      borderRadius: 28,
      background: `${s.acc}dd`,
      color: s.on,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      cursor: "pointer",
      zIndex: 50,
      boxShadow: `0 4px 16px ${s.acc}66`,
      border: `1px solid ${s.acc}88`,
    }}
  >
    <Plus size={fs(24)} strokeWidth={2.2} />
  </div>
);

// The second press of a double one lands on a sheet that has just come up under the finger: it must press nothing there.
const useLatePress = (open) => {
  const opened = useRef(null);
  useEffect(() => { opened.current = open ? performance.now() : null; }, [open]);
  const down = (e) => { if (opened.current !== null && e.detail > 1) e.preventDefault(); };      // nor select a word
  const click = (e) => {
    if (opened.current === null) return;
    const quick = e.nativeEvent.pointerType === "touch" && e.timeStamp - opened.current < 300;
    if (e.detail > 1 || quick) { e.stopPropagation(); e.preventDefault(); } else opened.current = null;
  };
  return [click, down];
};

export const Sheet = ({ s, open, onClose, title, children, managed }) => {
  // «back» closes it; the shell's own sheet is closed by the shell's history
  useBackLayer(!!open && !managed, onClose);
  const swipe = useSwipeDown(onClose);
  const [late, lateDown] = useLatePress(!!open);
  if (!open) return null;
  const isDayMode = s.text && parseInt(s.text.slice(1, 3), 16) < 0x80;
  const sheetShadow = isDayMode ? "0 -8px 48px rgba(60,80,70,0.15)" : "0 -8px 48px rgba(0,0,0,0.6)";
  return (
    <OutOfScroll>
      <div
        className="sheet-wrap"
        style={{
          position: "fixed",
          inset: 0,
          background: "transparent",
          zIndex: 20,
          display: "flex",
          alignItems: "flex-end",
        }}
        onClickCapture={late}
        onMouseDownCapture={lateDown}
        onClick={onClose}
      >
        <div className="glass sheet" {...swipe} onClick={(e) => e.stopPropagation()} style={{ boxShadow: sheetShadow }}>
        <div className="sheet-head">
          <div className="grab" />
          <div className="line-h">
            {title && <span className="page-title">{title}</span>}
            <button type="button" aria-label="Закрыть" onClick={onClose}><X size={fs(20)} /></button>
          </div>
        </div>
        <div className="sheet-body">
          <ErrorBoundary label="sheet" inline onBack={onClose}>{children}</ErrorBoundary>
        </div>
        </div>
      </div>
    </OutOfScroll>
  );
};

export function ActionRow({ s, icon, label, onClick, destructive }) {
  return (
    <div
      onClick={onClick}
      style={{
        display: "flex",
        alignItems: "center",
        gap: 12,
        padding: "12px 14px",
        background: s.card,
        border: `1px solid ${s.brd}`,
        borderRadius: 12,
        cursor: "pointer",
        color: destructive ? s.red : s.text,
      }}
    >
      <span style={{ display: "flex" }}>{icon}</span>
      <span style={{ fontSize: fs(14) }}>{label}</span>
    </div>
  );
}
