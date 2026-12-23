// Arcana: the day screen.
import React, { useEffect, useState } from "react";
import { useApi } from "../hooks/useApi";
import { rememberOwnerOffset } from "../sky/ownerClock.js";
import { adaptArcanaToday } from "../adapters";
import { CloudSun } from "lucide-react";
import { H } from "../theme.js";
import { plural } from "../helpers.js";
import { Bar, Empty, ErrorBox, Metric, PrioDot } from "../ui/primitives.jsx";
import { CashSheet, StatsSheet } from "./CashStats.jsx";
import { WEATHER_ICON, shortCity } from "../ui/weather.jsx";

// ═══════════════════════════════════════════════════════════════
// ARCANA — MY DAY (с фазой луны)
// ═══════════════════════════════════════════════════════════════

export function ArDay({ s, openClient, navigate, openMoonPhases }) {
  const [done, setDone] = useState({});
  const [accSheet, setAccSheet] = useState(false);
  const [cashSheet, setCashSheet] = useState(false);
  const pnlApi = useApi('/api/arcana/finance/pnl');
  const { data, loading, error, refetch } = useApi('/api/arcana/today');
  // the sky takes the owner's time zone from here instead of asking again
  useEffect(() => { rememberOwnerOffset(data?.tz_offset); }, [data]);
  const weatherApi = useApi('/api/weather');
  // «Встречи» для подписи = клиентские сессии (не триплеты, без self), #163
  const rawSessions = data?.client_sessions_today ?? 0;
  const rawWorks = data?.works_today?.length || 0;
  const tipApi = useApi(data ? `/api/arcana/tip?sessions=${rawSessions}&works=${rawWorks}` : null, [rawSessions, rawWorks]);

  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;

  const a = adaptArcanaToday(data);
  const moon = a.moon;
  const worksTotal = a.worksToday.length + a.worksOverdue.length;
  const worksDoneToday = (data?.works_done_today ?? Object.values(done).filter(Boolean).length);
  const worksTotalToday = data?.works_total_today ?? worksTotal;
  const incomeMonth = data?.income_month ?? a.monthBlock.inc;
  const accPct = data?.accuracy_pct ?? a.accuracy;
  const accChecked = data?.accuracy_checked ?? 0;
  const accTotal = data?.accuracy_total ?? 0;
  const pendingSessions = data?.pending_sessions ?? 0;
  const pendingRituals = data?.pending_rituals ?? 0;
  const pendingTotal = pendingSessions + pendingRituals;

  const allRows = [
    ...a.worksOverdue.map((o) => ({ ...o, _over: true })),
    ...a.worksToday.map((w) => ({ ...w, _over: false })),
  ];

  return (
    <>
      <div className="hero glass glow">
        <div className="hero-h">
          <div>
            <div className="hero-title">Мой день</div>
            <div style={{ fontSize: 13, opacity: 0.65, marginTop: 4, fontWeight: 500 }}>{tipApi.data?.tip ? `${tipApi.data.tip} 🌙` : "сегодня в практике спокойно 🌙"}</div>
          </div>
          <div className="hero-meta">
            <div>{a.date}</div>
            {weatherApi.data && <div style={{ marginTop: 3, whiteSpace: "nowrap", display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 4 }}>
              {React.createElement(WEATHER_ICON[weatherApi.data.kind] || CloudSun, { size: 14 })} {weatherApi.data.temp > 0 ? "+" : ""}{weatherApi.data.temp}° · {shortCity(weatherApi.data.city)}
            </div>}
          </div>
        </div>
        <div className="hero-metrics">
          <div style={{ flex: 1, cursor: "pointer" }} onClick={() => navigate?.("work")}>
            <Metric s={s} v={worksDoneToday} unit={`/${worksTotalToday}`} sub="работы" />
          </div>
          <div style={{ flex: 1, cursor: "pointer" }} onClick={() => setCashSheet(true)}>
            <Metric s={s} v={incomeMonth >= 1000 ? `${Math.round(incomeMonth / 1000)}к` : incomeMonth} unit="₽" sub="доход" accent={s.acc} />
          </div>
          <div style={{ flex: 1, cursor: "pointer" }} onClick={() => setAccSheet(true)}>
            <Metric s={s} v={`${accPct}%`} sub="точность" accent={s.amber} />
          </div>
        </div>
        <div className="hero-budget">
          <div
            style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6, fontSize: 13, fontWeight: 500, cursor: "pointer" }}
            onClick={() => navigate?.("sess", { filter: "wait" })}
          >
            <span style={{ opacity: 0.75 }}>Сбылось в практике</span>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontWeight: 500 }}>{accChecked} из {accTotal} проверено</span>
              <span
                title="Статистика"
                onClick={(e) => { e.stopPropagation(); setAccSheet(true); }}
                style={{ cursor: "pointer", opacity: 0.7, fontSize: 14, padding: "2px 4px" }}
              >📊</span>
            </span>
          </div>
          <Bar s={s} pct={accPct} color={s.amber} />
          {(pendingSessions > 0 || pendingRituals > 0) && (
            <div
              style={{ fontSize: 12, opacity: 0.6, marginTop: 6, cursor: "pointer" }}
              onClick={() => navigate?.("sess", { filter: "wait" })}
            >
              ⏳ {[
                pendingSessions > 0 && `${pendingSessions} ${plural(pendingSessions, "расклад", "расклада", "раскладов")}`,
                pendingRituals > 0 && `${pendingRituals} ${plural(pendingRituals, "ритуал", "ритуала", "ритуалов")}`,
              ].filter(Boolean).join(" · ")} {plural(pendingSessions + pendingRituals, "ждёт", "ждут", "ждут")} проверки
            </div>
          )}
        </div>
      </div>

      <div className="glass" onClick={() => openMoonPhases?.()} style={{ cursor: "pointer" }}>
        <div style={{ display: "flex", gap: 14, alignItems: "center" }}>
          <div style={{ fontSize: 46, lineHeight: 1, filter: "drop-shadow(0 0 12px rgba(255,240,220,0.45))" }}>{moon.glyph}</div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontFamily: "var(--f-display)", fontStyle: "italic", fontSize: 18, lineHeight: 1.1 }}>{moon.name}</div>
            <div style={{ fontSize: 11, opacity: 0.7, margin: "3px 0 7px" }}>{moon.note || `${moon.days} день цикла · освещение ${moon.illum}%`}</div>
            <Bar s={s} pct={moon.illum} color={s.acc} />
          </div>
        </div>
      </div>

      <div className="glass" style={{ padding: "14px 16px" }}>
        <div className="card-h">
          <span className="card-title">Расписание</span>
          <span className="card-meta">{allRows.length === 0 ? "пусто" : `${allRows.length} на сегодня`}</span>
        </div>
        {allRows.length === 0 && (
          <div style={{ padding: "12px 0", textAlign: "center" }}>
            <div style={{ fontSize: 14, fontWeight: 500, marginBottom: 4, fontFamily: H }}>Сегодня в практике спокойно 🌙</div>
            <div style={{ fontSize: 12, opacity: 0.6 }}>Загляни во вкладку «Работы».</div>
          </div>
        )}
        {allRows.map((r) => (
          <div key={r.id} className="sched-row" style={{ cursor: "pointer" }} onClick={() => navigate?.("work")}>
            {!r._over && <span className="s-time" style={r.time ? {} : { opacity: 0.4 }}>{r.time || "—"}</span>}
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="s-title">{r.title}</div>
              {r._over && (
                <div className="s-meta">
                  <span style={{ color: s.red, fontWeight: 600 }}>{r.days_ago} д назад</span>
                </div>
              )}
            </div>
            {r.cat && <div className="s-cat">{String(r.cat).split(" ")[0]}</div>}
            <PrioDot s={s} prio={r.prio} />
          </div>
        ))}
      </div>

      {accSheet && (
        <StatsSheet
          s={s}
          onClose={() => setAccSheet(false)}
        />
      )}
      {cashSheet && (
        <CashSheet
          s={s}
          pnl={pnlApi.data}
          onClose={() => setCashSheet(false)}
          onPaid={() => { setCashSheet(false); pnlApi.refetch?.(); refetch?.(); }}
        />
      )}
    </>
  );
}
