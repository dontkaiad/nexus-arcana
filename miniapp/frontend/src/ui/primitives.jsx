// Shared UI primitives: cards, pills, sheets, buttons.
import ErrorBoundary from "../components/ErrorBoundary.jsx";
import { Check, Plus, RefreshCw, X } from "lucide-react";
import { T, fs } from "../theme.js";
import { normPrio } from "../helpers.js";

// ═══════════════════════════════════════════════════════════════
// CORE COMPONENTS
// ═══════════════════════════════════════════════════════════════

export const Glass = ({ s, children, style, accent, glow, onClick }) => (
  <div
    className={`glass${glow ? " glow" : ""}${accent ? " accent-l" : ""}${onClick ? " tap" : ""}`}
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
  <div className="section-h">
    <span>{children}</span>
    {meta && <span className="meta">{meta}</span>}
    {action && <span>{action}</span>}
  </div>
);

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
  const label = text || "Загружаю";
  const cleanLabel = label.replace(/\.+$/, "");
  const size = 56;
  const orbitR = 22;
  // wave8.78: для дневного фона (зелёное небо) спиннер должен быть тёплым/контрастным,
  // иначе сейдж-акцент сливается с фоном. Определяем день по яркости текста.
  const isDayMode = s.text && parseInt(s.text.slice(1, 3), 16) < 0x80;
  const accent = isDayMode ? "#f4c66e" : s.acc;
  const halo   = isDayMode ? "#b07a2e" : s.acc;
  const coreInner = isDayMode ? "#fff2c8" : "#eef4ff";
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: 14,
        padding: "32px 12px",
      }}
    >
      <div style={{ position: "relative", width: size, height: size, animation: "nx-glow 2.4s ease-in-out infinite" }}>
        <div style={{
          position: "absolute", inset: -8, borderRadius: "50%",
          background: `radial-gradient(circle, ${isDayMode ? "#b07a2e30" : "#5a9a8a30"} 0%, transparent 65%)`,
          animation: "nx-pulse 2.4s ease-in-out infinite",
        }} />
        {isDayMode ? (
          <svg width={size} height={size} viewBox="0 0 56 56" xmlns="http://www.w3.org/2000/svg">
            <defs>
              <radialGradient id="spinGrad" cx="35%" cy="30%" r="70%">
                <stop offset="0%" stopColor="#fff2c8" />
                <stop offset="40%" stopColor="#f4c66e" />
                <stop offset="100%" stopColor="#b07a2e" />
              </radialGradient>
            </defs>
            <circle cx="28" cy="28" r="26" fill="#f4c66e" opacity="0.15" />
            <circle cx="28" cy="28" r="20" fill="none" stroke="#f4c66e" strokeWidth="0.8" opacity="0.6" />
            <circle cx="28" cy="28" r="14" fill="url(#spinGrad)" />
            <circle cx="23" cy="24" r="2.2" fill="#8a5a28" opacity="0.5" />
            <circle cx="33" cy="28" r="1.6" fill="#8a5a28" opacity="0.45" />
            <circle cx="25" cy="33" r="1.2" fill="#8a5a28" opacity="0.4" />
            <circle cx="31" cy="21" r="0.9" fill="#8a5a28" opacity="0.45" />
          </svg>
        ) : (
          <svg width={size} height={size} viewBox="0 0 56 56" xmlns="http://www.w3.org/2000/svg">
            <defs>
              <radialGradient id="spinGradN" cx="35%" cy="30%" r="70%">
                <stop offset="0%" stopColor="#ffffff" />
                <stop offset="40%" stopColor="#d4dce8" />
                <stop offset="100%" stopColor="#6b7590" />
              </radialGradient>
            </defs>
            <circle cx="28" cy="28" r="26" fill="#d4dce8" opacity="0.12" />
            <circle cx="28" cy="28" r="20" fill="none" stroke="#d4dce8" strokeWidth="0.8" opacity="0.5" />
            <circle cx="28" cy="28" r="14" fill="url(#spinGradN)" />
            <circle cx="23" cy="24" r="2.2" fill="#4a5470" opacity="0.5" />
            <circle cx="33" cy="28" r="1.6" fill="#4a5470" opacity="0.45" />
            <circle cx="25" cy="33" r="1.2" fill="#4a5470" opacity="0.4" />
            <circle cx="31" cy="21" r="0.9" fill="#4a5470" opacity="0.45" />
          </svg>
        )}
        {/* orbit ring + dots */}
        <div style={{ position: "absolute", inset: 0, borderRadius: "50%", border: `1px dashed ${isDayMode ? "#8a5a28bb" : "#7ac0b0bb"}` }} />
        <div style={{ position: "absolute", inset: 0, animation: "nx-orbit 1.6s linear infinite" }}>
          {[0, 120, 240].map((deg, i) => (
            <div key={i} style={{
              position: "absolute", top: "50%", left: "50%",
              width: 5, height: 5, borderRadius: "50%",
              background: isDayMode ? "#8a5a28" : "#7ac0b0",
              boxShadow: `0 0 6px ${isDayMode ? "#b07a2e" : "#5a9a8a"}`,
              transform: `rotate(${deg}deg) translate(${orbitR}px) rotate(-${deg}deg) translate(-50%, -50%)`,
            }} />
          ))}
        </div>
      </div>
      <div
        style={{
          display: "inline-flex", alignItems: "baseline", gap: 2,
          color: s.text, fontSize: fs(13), fontStyle: "italic", letterSpacing: 0.3,
        }}
      >
        <span>{cleanLabel}</span>
        <span style={{ display: "inline-block", animation: "nx-dot 1.2s ease-in-out infinite", animationDelay: "0s" }}>.</span>
        <span style={{ display: "inline-block", animation: "nx-dot 1.2s ease-in-out infinite", animationDelay: "0.15s" }}>.</span>
        <span style={{ display: "inline-block", animation: "nx-dot 1.2s ease-in-out infinite", animationDelay: "0.3s" }}>.</span>
      </div>
    </div>
  );
};

export const ErrorBox = ({ s, error, refetch }) => (
  <div className="glass accent-l" style={{ "--accent": "var(--nx-red)", padding: "14px 16px" }}>
    <div style={{ fontFamily: "var(--f-display)", fontStyle: "italic", fontSize: 18, fontWeight: 500, color: "var(--nx-red)", marginBottom: 6 }}>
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
      color: "#fff",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      cursor: "pointer",
      zIndex: 50,
      boxShadow: `0 4px 16px ${s.acc}66`,
      backdropFilter: "blur(12px)",
      border: `1px solid ${s.acc}88`,
    }}
  >
    <Plus size={fs(24)} strokeWidth={2.2} />
  </div>
);

export const Sheet = ({ s, open, onClose, title, children }) => {
  if (!open) return null;
  const isDayMode = s.text && parseInt(s.text.slice(1, 3), 16) < 0x80;
  const sheetBorder = isDayMode ? "rgba(255,255,255,0.6)" : "rgba(180,188,215,0.3)";
  const sheetShadow = isDayMode ? "0 -8px 48px rgba(60,80,70,0.15)" : "0 -8px 48px rgba(0,0,0,0.6)";
  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "transparent",
        zIndex: 20,
        display: "flex",
        alignItems: "flex-end",
      }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: "100%",
          background: s.card,
          backdropFilter: "blur(40px)",
          WebkitBackdropFilter: "blur(40px)",
          boxShadow: sheetShadow,
          borderTop: `1px solid ${sheetBorder}`,
          borderTopLeftRadius: 22,
          borderTopRightRadius: 22,
          padding: "14px 16px 96px",
          maxHeight: "86%",
          overflowY: "auto",
        }}
      >
        <div
          style={{
            width: 36,
            height: 4,
            borderRadius: 2,
            background: s.brd,
            margin: "0 auto 14px",
          }}
        />
        {title && (
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: 14,
            }}
          >
            <span className="page-title">{title}</span>
            <span
              onClick={onClose}
              style={{ color: s.tS, cursor: "pointer", display: "flex" }}
            >
              <X size={fs(20)} />
            </span>
          </div>
        )}
        <ErrorBoundary label="sheet" inline onBack={onClose}>{children}</ErrorBoundary>
      </div>
    </div>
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
        backdropFilter: "blur(10px)",
        cursor: "pointer",
        color: destructive ? s.red : s.text,
      }}
    >
      <span style={{ display: "flex" }}>{icon}</span>
      <span style={{ fontSize: fs(14) }}>{label}</span>
    </div>
  );
}
