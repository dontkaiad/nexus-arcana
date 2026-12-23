// Nexus: «Мой день» and the streak card.
import React, { useEffect, useState } from "react";
import { useApi } from "../hooks/useApi";
import { rememberOwnerOffset } from "../sky/ownerClock.js";
import { adaptToday } from "../adapters";
import { apiPost } from "../api";
import { CloudSun, Flame as LucideFlame, RefreshCw } from "lucide-react";
import { Bar, Chk, Empty, ErrorBox, Metric, PrioDot } from "../ui/primitives.jsx";
import { WEATHER_ICON, shortCity } from "../ui/weather.jsx";

// wave8.2: поддержка **жирного** в коротких текстах (СДВГ-совет и т.п.)
export function renderBoldMd(text) {
  if (!text) return null;
  const parts = String(text).split(/(\*\*[^*]+\*\*)/g);
  return parts.map((p, i) =>
    p.startsWith("**") && p.endsWith("**") ? (
      <strong key={i} style={{ fontWeight: 700 }}>{p.slice(2, -2)}</strong>
    ) : (
      <span key={i}>{p}</span>
    )
  );
}

// ═══════════════════════════════════════════════════════════════
// STREAK ACHIEVED CARD — holo foil for current_streak >= 3
// ═══════════════════════════════════════════════════════════════

const NX_HOLO = {
  cyan: "#a8e0d2", magenta: "#e1a8c8", gold: "#e8c887",
  violet: "#bfa2dc", amber: "#d4a35a", ember: "#b07a2e",
};

function streakRank(current) {
  if (current >= 100) return "INVICTUS";
  if (current >= 30) return "PHOENIX";
  if (current >= 7) return "HELIOS";
  return "SOLARIS";
}

function CardSunSigil({ size = 60 }) {
  const rays = [];
  for (let i = 0; i < 24; i++) {
    const a = (i * Math.PI * 2) / 24;
    const long = i % 3 === 0;
    const r1 = 22, r2 = long ? 36 : 30;
    rays.push(
      <line key={i}
        x1={50 + Math.cos(a) * r1} y1={50 + Math.sin(a) * r1}
        x2={50 + Math.cos(a) * r2} y2={50 + Math.sin(a) * r2}
        stroke="#5a3c10" strokeWidth="0.9" strokeLinecap="round" strokeOpacity="0.85" />
    );
  }
  const ticks = [];
  for (let i = 0; i < 36; i++) {
    const a = (i * Math.PI * 2) / 36;
    const r1 = 19, r2 = i % 3 === 0 ? 21 : 20.2;
    ticks.push(
      <line key={`t${i}`}
        x1={50 + Math.cos(a) * r1} y1={50 + Math.sin(a) * r1}
        x2={50 + Math.cos(a) * r2} y2={50 + Math.sin(a) * r2}
        stroke="#5a3c10" strokeWidth="0.5" strokeOpacity="0.55" />
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 100 100" fill="none"
         style={{ filter: "drop-shadow(0 1px 0 rgba(255,250,235,0.5))" }}>
      <circle cx="50" cy="50" r="46" stroke="#5a3c10" strokeWidth="0.5" strokeOpacity="0.45" fill="none" strokeDasharray="1 4" />
      <path d="M50 16 L74 56 L26 56 Z" stroke="#5a3c10" strokeWidth="0.7" strokeOpacity="0.55" fill="none" strokeLinejoin="round" />
      <path d="M50 84 L26 44 L74 44 Z" stroke="#5a3c10" strokeWidth="0.7" strokeOpacity="0.4" fill="none" strokeLinejoin="round" />
      <circle cx="50" cy="50" r="22" stroke="#5a3c10" strokeWidth="0.9" strokeOpacity="0.7" fill="none" />
      {ticks}
      {rays}
      <circle cx="50" cy="50" r="14" fill="#f4e3c1" />
      <circle cx="50" cy="50" r="14" stroke="#5a3c10" strokeWidth="1" fill="none" />
      <path d="M40 50 Q50 42 60 50 Q50 58 40 50 Z" stroke="#5a3c10" strokeWidth="0.9" fill="rgba(255,250,235,0.6)" />
      <circle cx="50" cy="50" r="3.2" fill="#5a3c10" />
      <circle cx="51" cy="49" r="0.9" fill="#f4e3c1" />
      <line x1="50" y1="44" x2="50" y2="40" stroke="#5a3c10" strokeWidth="0.6" strokeLinecap="round" />
      <line x1="50" y1="56" x2="50" y2="60" stroke="#5a3c10" strokeWidth="0.6" strokeLinecap="round" />
    </svg>
  );
}

// #207: fluid holo-плитка стрика. Тянется по ширине И высоте ячейки как
// соседние `.metric` (flex:1); ВСЕ внутренние размеры фиксированные, солнечный
// сигил — центрированный watermark фикс. размера, обрезается `overflow:hidden`.
function StreakAchievedCard({ current, best, lastDateIso, todayIso, onClick }) {
  const cur = Math.max(0, current | 0);
  const bst = Math.max(cur, best | 0);
  const pad3 = (n) => String(n).padStart(3, "0");
  const serial = `${pad3(cur)}/${pad3(bst)}`;
  const rank = streakRank(cur);
  const badge = (lastDateIso && todayIso && lastDateIso === todayIso) ? "+1" : "🔥";

  return (
    <div onClick={onClick} className="streak-card" style={{
      position: "relative", width: "100%", height: "100%", minHeight: 74,
      borderRadius: 14, overflow: "hidden",
      cursor: onClick ? "pointer" : "default",
      animation: "nx-mcard-in 900ms cubic-bezier(.2,.8,.2,1) both",
      boxShadow: "0 1px 0 rgba(255,255,255,0.6) inset, 0 10px 24px -14px rgba(80,55,20,0.5)",
    }}>
      <div aria-hidden style={{
        position: "absolute", inset: 0,
        background: "linear-gradient(135deg, rgba(255,253,248,0.92) 0%, rgba(244,227,193,0.85) 55%, rgba(212,163,90,0.5) 100%)",
      }} />
      <div aria-hidden style={{
        position: "absolute", inset: 0,
        backgroundImage: "linear-gradient(rgba(90,60,16,0.08) 1px, transparent 1px), linear-gradient(90deg, rgba(90,60,16,0.08) 1px, transparent 1px)",
        backgroundSize: "16px 16px",
        maskImage: "radial-gradient(circle at 50% 50%, black 18%, transparent 78%)",
        WebkitMaskImage: "radial-gradient(circle at 50% 50%, black 18%, transparent 78%)",
      }} />
      {/* солнечный сигил — фикс. размер, центр, обрезается контейнером */}
      <div aria-hidden style={{
        position: "absolute", top: "50%", left: "50%",
        transform: "translate(-50%, -50%)", opacity: 0.16, pointerEvents: "none",
      }}>
        <CardSunSigil size={78} />
      </div>
      <div aria-hidden style={{
        position: "absolute", inset: 0,
        background: `conic-gradient(from var(--nx-mcard-angle, 0deg) at 50% 50%, ${NX_HOLO.cyan}55 0deg, ${NX_HOLO.gold}77 90deg, ${NX_HOLO.magenta}55 180deg, ${NX_HOLO.violet}44 270deg, ${NX_HOLO.cyan}55 360deg)`,
        mixBlendMode: "soft-light",
        animation: "nx-mcard-holo 7s linear infinite",
        opacity: 0.9,
      }} />
      <div aria-hidden style={{
        position: "absolute", inset: 0, borderRadius: 14, padding: 1.4,
        background: `linear-gradient(120deg, ${NX_HOLO.cyan}, ${NX_HOLO.magenta}, ${NX_HOLO.gold}, ${NX_HOLO.amber}, ${NX_HOLO.violet}, ${NX_HOLO.cyan})`,
        backgroundSize: "300% 100%",
        WebkitMask: "linear-gradient(#fff,#fff) content-box, linear-gradient(#fff,#fff)",
        WebkitMaskComposite: "xor", maskComposite: "exclude",
        animation: "nx-holo-border 4s linear infinite",
        opacity: 0.9,
      }} />
      <div aria-hidden style={{ position: "absolute", inset: 0, overflow: "hidden", pointerEvents: "none" }}>
        <div style={{
          position: "absolute", top: 0, bottom: 0, width: "45%",
          background: "linear-gradient(115deg, transparent 0%, rgba(255,250,235,0.5) 50%, transparent 100%)",
          mixBlendMode: "overlay",
          animation: "nx-holo-shine 5s ease-in-out infinite",
        }} />
      </div>

      {/* идентификатор карточки: ранг + серийник */}
      <div style={{
        position: "absolute", top: 6, left: 8,
        fontFamily: "var(--f-mono)", fontSize: 7, letterSpacing: "0.14em",
        textTransform: "uppercase", opacity: 0.72, lineHeight: 1, color: "#3d2a10",
      }}>{rank}<span className="streak-serial"> · {serial}</span></div>
      <div style={{
        position: "absolute", top: 5, right: 6,
        display: "inline-flex", alignItems: "center", gap: 3,
        padding: "2px 5px", borderRadius: 999,
        border: "0.8px solid rgba(80,55,20,0.5)",
        background: `linear-gradient(135deg, rgba(255,250,235,0.9), ${NX_HOLO.gold}44, rgba(255,250,235,0.85))`,
        fontFamily: "var(--f-mono)", fontSize: 7, fontWeight: 700,
        letterSpacing: "0.1em", textTransform: "uppercase", color: "#5a3c10", lineHeight: 1,
      }}>
        <span style={{
          width: 3, height: 3, borderRadius: "50%", background: "#5a3c10",
          boxShadow: `0 0 4px ${NX_HOLO.ember}cc`,
          animation: "nx-mcard-pulse 2s ease-in-out infinite",
        }} />
        <span>{badge}</span>
      </div>

      {/* число+подпись центрированы — на одной высоте с подписями соседних
          .metric (align-items:stretch + justify-content:center там же).
          Раньше блок был прижат к низу, чтобы не перекрывать солнечный
          сигил-watermark, но сигил — кольцо с пустой серединой, число туда
          и так попадает не перекрывая лучи (#207/#236). */}
      <div style={{
        position: "absolute", inset: 0, padding: 8, color: "#3d2a10",
        display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
      }}>
        <span style={{
          fontFamily: "var(--f-display)", fontSize: 28, fontWeight: 500, lineHeight: 1,
          display: "inline-flex", alignItems: "flex-end", gap: 2,
        }}>
          {/* тот же ~-5px translateY, что .streak-v .flame — визуальный низ
              пламени (не геометрический бокс SVG) на одной линии с цифрой */}
          <LucideFlame size={18} fill="currentColor"
            style={{ color: "#b07a2e", flexShrink: 0, transform: "translateY(-5px)" }} />
          {cur}
        </span>
        <span style={{
          fontSize: 12, marginTop: 6, fontWeight: 600, letterSpacing: "0.3px",
          textTransform: "uppercase", opacity: 0.72,
        }}>стрик</span>
      </div>
    </div>
  );
}

export function NxDay({ s, openTask, navigate, openStreaks }) {
  const [done, setDone] = useState({});
  const { data, loading, error, refetch } = useApi('/api/today');
  // the sky takes the owner's time zone from here instead of asking again
  useEffect(() => { rememberOwnerOffset(data?.tz_offset); }, [data]);
  // wave6.5: погода (календарь стриков теперь только в StreaksSheet)
  const weatherApi = useApi('/api/weather');

  // #207: карточка стрика — fluid holo-плитка, тянется как соседние `.metric`
  // (flex:1), рисунок-сигил фикс. размера и всегда внутри. Больше не меряем
  // ячейку и не масштабируем контент от ширины.

  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;

  const t = adaptToday(data);
  const doneCount = Object.values(done).filter(Boolean).length;
  // «Мой день» 0/N — только задачи с дедлайном/напоминанием на сегодня;
  // бэклог без даты (t.noDate) в счётчик не входит.
  const total = t.progressTotal;
  const leftPct = Math.round((t.spentDay / t.budgetDay) * 100);
  // Toggle done ↔ not started. Задача остаётся в списке локально — refetch не делаем,
  // чтобы пользователь мог отменить случайное закрытие повторным тапом.
  const toggle = async (id) => {
    if (!id) return;
    const nowDone = !!done[id];
    setDone((p) => ({ ...p, [id]: !nowDone }));
    try {
      await apiPost(`/api/tasks/${id}/${nowDone ? "reopen" : "done"}`);
    } catch (_) {
      setDone((p) => ({ ...p, [id]: nowDone }));
    }
  };

  return (
    <>
      <div className="hero glass">
        <div className="hero-h">
          <div>
            <div className="hero-title">Мой день</div>
            <div style={{ fontSize: 13, opacity: 0.7, marginTop: 4, fontWeight: 500 }}>
              {weatherApi.data?.tip || "хорошего дня"}
            </div>
          </div>
          <div className="hero-meta">
            <div style={{ whiteSpace: "nowrap" }}>{t.date}</div>
            {weatherApi.data && <div style={{ marginTop: 3, whiteSpace: "nowrap", display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 4 }}>
              {React.createElement(WEATHER_ICON[weatherApi.data.kind] || CloudSun, { size: 14 })} {weatherApi.data.temp > 0 ? "+" : ""}{weatherApi.data.temp}° · {shortCity(weatherApi.data.city)}
            </div>}
          </div>
        </div>
        <div className="hero-metrics">
          <div style={{ flex: 1, minWidth: 0, cursor: "pointer" }} onClick={() => navigate?.("tasks")}>
            <Metric s={s} v={doneCount} unit={`/${total}`} sub="задачи" />
          </div>
          <div style={{ flex: 1, minWidth: 0, cursor: "pointer" }} onClick={() => navigate?.("fin")}>
            {/* было sub="свободно" — путалось с ботовским «Свободных» (другая
                величина: доход−фикс−долг−траты, а тут только остаток лимитов
                по категориям). Разные подписи — разные метрики. */}
            <Metric s={s} v={`${Math.round(t.discretionaryFree / 1000)}к`} unit="₽" sub="по лимитам" />
          </div>
          {t.streak >= 3 ? (
            <div style={{ flex: 1, minWidth: 0, display: "flex" }}>
              <StreakAchievedCard
                current={t.streak}
                best={t.streakBest || t.streak}
                lastDateIso={t.streakLastDate}
                todayIso={t.todayIso}
                onClick={() => openStreaks?.()}
              />
            </div>
          ) : (
            <div style={{ flex: 1, cursor: "pointer" }} onClick={() => openStreaks?.()}>
              <Metric s={s} v={<span className="streak-v"><LucideFlame size={20} fill="currentColor" style={{ flexShrink: 0, color: s.amber }} className="flame" />{t.streak}</span>} sub="стрик" accent={s.amber} />
            </div>
          )}
        </div>
        <div className="hero-budget">
          <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6, fontSize: 13, fontWeight: 500, cursor: "pointer" }} onClick={() => navigate?.("fin")}>
            <span style={{ opacity: 0.75 }}>Бюджет дня</span>
            <span style={{ color: leftPct > 85 ? s.red : leftPct > 60 ? s.amber : undefined, fontWeight: 500 }}>{t.budgetDay.toLocaleString()} ₽ · {t.budgetDay && Number.isFinite(leftPct) ? `${leftPct}%` : "—"}</span>
          </div>
          <Bar s={s} pct={leftPct} color={leftPct > 85 ? s.red : leftPct > 60 ? s.amber : s.acc} />
          <div style={{ fontSize: 12, opacity: 0.6, marginTop: 6 }}>потрачено {t.spentDay.toLocaleString()} ₽ из {t.budgetDay.toLocaleString()} ₽</div>
        </div>
      </div>

      {t.adhdTip && (
        <div className="tip glass">
          <div className="tip-h">
            <span>🦋 СДВГ-совет</span>
            <RefreshCw size={15} style={{ cursor: "pointer", opacity: 0.6 }} onClick={async () => { try { await apiPost("/api/today/refresh-tip"); refetch(); } catch (_) {} }} />
          </div>
          <div className="tip-body">{renderBoldMd(t.adhdTip)}</div>
        </div>
      )}

      <div className="glass" style={{ padding: "14px 16px" }}>
        <div className="card-h">
          <span className="card-title">Расписание</span>
          <span className="card-meta">{(t.overdue.length + t.scheduled.length) === 0 ? "пусто" : `${t.overdue.length + t.scheduled.length} на сегодня`}</span>
        </div>
        {t.overdue.length === 0 && t.scheduled.length === 0 && (
          <div style={{ padding: "12px 0", textAlign: "center" }}>
            <div style={{ fontSize: 14, fontWeight: 500, marginBottom: 4 }}>На сегодня пусто — отдыхай ✨</div>
            <div style={{ fontSize: 12, opacity: 0.6 }}>Загляни во вкладку «Задачи».</div>
          </div>
        )}
        {t.overdue.map((o) => (
          <div key={o.id} className="sched-row" style={{ opacity: done[o.id] ? 0.45 : 1, cursor: "pointer" }} onClick={() => openTask(o)}>
            <Chk s={s} done={done[o.id]} onClick={(e) => { e.stopPropagation(); toggle(o.id); }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className={`s-title${done[o.id] ? " done" : ""}`}>{o.title}</div>
              <div className="s-meta">
                <span style={{ color: s.red, fontWeight: 600 }}>{o.days} д назад</span>
                {o.rpt && <span>{o.rpt}</span>}
              </div>
            </div>
            {o.cat && <div className="s-cat">{String(o.cat).split(" ")[0]}</div>}
            <PrioDot s={s} prio={o.prio} />
          </div>
        ))}
        {t.scheduled.map((x) => (
          <div key={x.id} className="sched-row" style={{ opacity: done[x.id] ? 0.45 : 1, cursor: "pointer" }} onClick={() => openTask(x)}>
            <span className="s-time" style={x.time ? {} : { opacity: 0.4 }}>{x.time || "—"}</span>
            <Chk s={s} done={done[x.id]} onClick={(e) => { e.stopPropagation(); toggle(x.id); }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className={`s-title${done[x.id] ? " done" : ""}`}>{x.title}</div>
              <div className="s-meta">
                {x.date && <span>{x.date}</span>}
                {x.rpt && <span>{x.rpt}</span>}
                {x.streak > 0 && <span>🔥 {x.streak}</span>}
              </div>
            </div>
            {x.cat && <div className="s-cat">{String(x.cat).split(" ")[0]}</div>}
            <PrioDot s={s} prio={x.prio} />
          </div>
        ))}
      </div>
    </>
  );
}
