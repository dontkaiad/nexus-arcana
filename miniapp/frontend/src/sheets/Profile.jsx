// Streaks, moon phases and ADHD sheets.
import { useApi } from "../hooks/useApi";
import { adaptAdhd, formatDate } from "../adapters";
import { H, T, fs } from "../theme.js";
import { Empty, ErrorBox, Glass } from "../ui/primitives.jsx";
import { renderBoldMd } from "../nexus/Day.jsx";

export function StreaksSheet({ s, open }) {
  const { data, loading, error } = useApi(open ? "/api/streaks" : null, [open]);
  const week = useApi(open ? "/api/streaks/week" : null, [open]);
  if (!open) return null;
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} />;

  const weekDays = week?.data?.days || [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <Glass s={s} accent={s.amber} glow>
        <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
          <div style={{ fontSize: fs(42) }}>🔥</div>
          <div style={{ flex: 1 }}>
            <div style={{ fontFamily: H, fontSize: fs(22), fontWeight: 500 }}>
              {data?.current || 0} дней
            </div>
            <div style={{ fontSize: fs(12), color: s.tM }}>
              Лучший: {data?.best || 0}
              {data?.last_activity_date ? ` · последний раз ${formatDate(data.last_activity_date)}` : ""}
            </div>
          </div>
        </div>
        {/* #55: какая задача засчитана сегодня — даёт контроль и помогает
            вспомнить что закрыла. Показываем только если бэкенд вернул
            last_task (есть title и активность сегодня). */}
        {data?.last_task?.title && (
          <div style={{
            marginTop: 10, paddingTop: 8,
            borderTop: `1px solid ${s.brd}`,
            fontSize: fs(13), color: s.text,
            display: "flex", gap: 6, alignItems: "baseline",
          }}>
            <span style={{ color: s.acc, fontWeight: 500 }}>✓</span>
            <span style={{ flex: 1, minWidth: 0, wordBreak: "break-word" }}>
              {data.last_task.title}
            </span>
            {data.last_task.at && (
              <span style={{ color: s.tS, fontSize: fs(11), flexShrink: 0 }}>
                {data.last_task.at.slice(11, 16)}
              </span>
            )}
          </div>
        )}
      </Glass>

      {weekDays.length > 0 && (
        <Glass s={s}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 8 }}>Последние 7 дней</div>
          <div style={{ display: "flex", gap: 6, justifyContent: "space-between" }}>
            {weekDays.map((d, i) => (
              <div key={i} style={{ flex: 1, textAlign: "center" }}>
                <div style={{
                  aspectRatio: "1/1",
                  borderRadius: 8,
                  border: d.is_today ? `2px solid ${s.amber}` : `1px solid ${s.brd}`,
                  background: d.has_activity ? `${s.amber}44` : "transparent",
                  display: "flex", alignItems: "center", justifyContent: "center",
                  fontSize: fs(18),
                }}>
                  {d.has_activity ? "🔥" : ""}
                </div>
                <div style={{ fontSize: fs(10), color: s.tS, marginTop: 3 }}>{d.weekday}</div>
              </div>
            ))}
          </div>
        </Glass>
      )}

      <PerTaskStreaks s={s} list={data?.per_task || []} />
    </div>
  );
}

function PerTaskStreaks({ s, list }) {
  const active = list.filter((x) => (x.current || 0) > 0);
  const broken = list.filter((x) => (x.current || 0) === 0 && (x.best || 0) > 0);

  if (list.length === 0) {
    return (
      <div style={{ fontSize: fs(12), color: s.tM, textAlign: "center", padding: "12px 0" }}>
        Закрой задачу сегодня, чтобы запустить счётчик ✨
      </div>
    );
  }

  return (
    <>
      {active.length > 0 && (
        <Glass s={s}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 8 }}>По задачам</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {active.map((t) => (
              <div key={t.task_id} style={{
                display: "flex", alignItems: "center", gap: 12,
                padding: "6px 4px",
              }}>
                <div style={{
                  fontSize: fs(22), fontFamily: H, color: s.amber,
                  fontWeight: 500, minWidth: 44, textAlign: "right",
                }}>
                  🔥{t.current}
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500,
                                whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    {t.title || "—"}
                  </div>
                  <div style={{ fontSize: fs(10), color: s.tS, marginTop: 1 }}>
                    {t.repeat || ""}{t.best > t.current ? ` · лучший ${t.best}` : ""}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </Glass>
      )}
      {broken.length > 0 && (
        <Glass s={s} style={{ opacity: 0.7 }}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 8 }}>💔 Прерванные</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {broken.map((t) => (
              <div key={t.task_id} style={{
                display: "flex", justifyContent: "space-between", alignItems: "center",
                fontSize: fs(12), color: s.tM,
              }}>
                <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {t.title || "—"}
                </span>
                <span style={{ fontSize: fs(11), color: s.tS }}>лучший {t.best}</span>
              </div>
            ))}
          </div>
        </Glass>
      )}
    </>
  );
}

export function MoonPhasesSheet({ s, open }) {
  const { data, loading, error } = useApi(open ? "/api/arcana/moon-phases?count=4" : null, [open]);
  if (!open) return null;
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} />;

  const current = data?.current || {};
  const upcoming = data?.upcoming || [];
  const isRising = current.idx <= 3;  // 0..3 — растущая, 4..7 — убывающая

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <Glass s={s} accent={s.acc} glow>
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
