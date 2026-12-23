// Streaks, moon phases and ADHD sheets.
import { useApi } from "../hooks/useApi";
import { adaptAdhd, formatDate } from "../adapters";
import { H, T, fs } from "../theme.js";
import { Empty, ErrorBox, Glass } from "../ui/primitives.jsx";

// wave8.2: поддержка **жирного** в коротких текстах
function renderBoldMd(text) {
  if (!text) return null;
  return String(text).split(/(\*\*[^*]+\*\*)/g).map((p, i) =>
    p.startsWith("**") && p.endsWith("**") ? <strong key={i}>{p.slice(2, -2)}</strong> : <span key={i}>{p}</span>);
}

export function MoonPhasesSheet({ s, open }) {
  const { data, loading, error, refetch } = useApi(open ? "/api/arcana/moon-phases?count=4" : null, [open]);
  if (!open) return null;
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;

  const current = data?.current || {};
  const upcoming = data?.upcoming || [];
  const isRising = current.idx <= 3;  // 0..3 — растущая, 4..7 — убывающая

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <Glass s={s} accent={s.acc}>
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <div style={{ fontSize: fs(64), filter: "drop-shadow(0 0 10px rgba(255,255,255,0.3))" }}>
            {current.glyph}
          </div>
          <div style={{ flex: 1 }}>
            <div style={{ ...T.h1 }}>
              {current.name}
            </div>
            <div style={{ fontSize: fs(14), color: s.text, opacity: 0.85, marginTop: 4 }}>
              освещённость {current.illum}% · {isRising ? "растущая" : "убывающая"}
            </div>
          </div>
        </div>
      </Glass>

      <div style={{ ...T.h1, marginBottom: 6 }}>Ближайшие фазы</div>
      {upcoming.map((p, i) => {
        const dt = p.date ? new Date(p.date) : null;
        const today = new Date();
        const daysAway = dt ? Math.round((dt - today) / (1000 * 60 * 60 * 24)) : null;
        return (
          <Glass key={i} s={s} style={{ padding: "10px 14px", marginBottom: 4 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <div style={{ fontSize: fs(32) }}>{p.glyph}</div>
              <div style={{ flex: 1 }}>
                <div style={{ ...T.h2, color: s.text }}>{p.name}</div>
                <div style={{ fontSize: fs(12), color: s.text, opacity: 0.75 }}>
                  {formatDate(p.date)}{daysAway !== null && daysAway > 0 ? ` · через ${daysAway} ${daysAway === 1 ? "день" : "дн."}` : ""}
                </div>
              </div>
            </div>
          </Glass>
        );
      })}
    </div>
  );
}

export function AdhdSheet({ s, open }) {
  const { data, loading, error, refetch } = useApi(open ? "/api/memory/adhd" : null, [open]);
  if (!open) return null;
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const view = adaptAdhd(data);
  const sections = [
    { key: "patterns",   title: "Паттерны",    glyph: "🔄", items: view.groups.patterns },
    { key: "strategies", title: "Стратегии",   glyph: "💡", items: view.groups.strategies },
    { key: "triggers",   title: "Триггеры",    glyph: "⚡", items: view.groups.triggers },
    { key: "specifics",  title: "Особенности", glyph: "📌", items: view.groups.specifics },
  ].filter((sec) => sec.items.length > 0);
  return (
    <>
      <Glass s={s} accent={s.acc} style={{ padding: "12px 14px", marginBottom: 12 }}>
        <div style={{ fontSize: fs(13), color: s.text, lineHeight: 1.6, whiteSpace: "pre-wrap" }}>
          {view.profile ? renderBoldMd(view.profile) : "Профиль пока не сгенерирован."}
        </div>
      </Glass>
      {/* #48 minimum: каждая секция Паттерны/Стратегии/Триггеры/Особенности
          в стеклянный блок (как «Мой день»). Полный design-pass с
          типографикой/чипами вынесен отдельным issue. */}
      {sections.map((sec) => (
        <Glass key={sec.key} s={s} style={{ padding: "12px 14px", marginBottom: 10 }}>
          <div style={{ ...T.sub, color: s.text, marginBottom: 8 }}>
            {sec.glyph} {sec.title} ({sec.items.length})
          </div>
          {sec.items.map((it, i) => (
            <div
              key={i}
              style={{
                fontSize: fs(13),
                color: s.text,
                opacity: 0.85,
                fontStyle: "italic",
                padding: "3px 0",
                lineHeight: 1.5,
              }}
            >
              • {it}
            </div>
          ))}
        </Glass>
      ))}
    </>
  );
}
