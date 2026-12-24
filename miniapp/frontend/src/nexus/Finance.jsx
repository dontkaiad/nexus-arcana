// Nexus: finance tab and its drill-down sheets.
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptFinanceCushion, adaptFinanceGoals, adaptFinanceLimits, adaptFinanceMonth, adaptFinanceToday, formatDate, formatMonth, formatShortDate } from "../adapters";
import { apiPost } from "../api";
import { H, T, fs } from "../theme.js";
import { fmtDate } from "../helpers.js";
import { Bar, Empty, ErrorBox, Glass, Metric, Pill, SectionLabel, Sheet } from "../ui/primitives.jsx";
import { Input, SubmitBtn } from "../ui/forms.jsx";

// ═══════════════════════════════════════════════════════════════
// NEXUS — FINANCE
// ═══════════════════════════════════════════════════════════════

const _nowMonthStr = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
};

const _nowDayStr = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

export function NxFinance({ s }) {
  const [tab, setTab] = useState("today");
  const [finMonth, setFinMonth] = useState(_nowMonthStr);  // YYYY-MM для вкладки «Месяц»
  const [finDay, setFinDay] = useState(_nowDayStr);  // YYYY-MM-DD для вкладки «Сегодня»
  const [drillCat, setDrillCat] = useState(null);  // wave6.1.2
  const [drillDebt, setDrillDebt] = useState(null);  // wave8.51
  const [drillGoal, setDrillGoal] = useState(null);  // #44 — null | {} (создание) | goal
  // Бэкенд GET /finance?view=month&month=YYYY-MM уже поддерживал произвольный
  // месяц — не хватало только UI навигации на фронте. Тот же паттерн для дня.
  const finPath = tab === "month"
    ? `/api/finance?view=month&month=${finMonth}`
    : tab === "today"
    ? `/api/finance?view=today&date=${finDay}`
    : `/api/finance?view=${tab}`;
  const { data, loading, error, refetch } = useApi(finPath, [tab, finMonth, finDay]);

  const shiftFinMonth = (delta) => {
    const [y, m] = finMonth.split("-").map(Number);
    const d = new Date(y, m - 1 + delta, 1);
    setFinMonth(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
  };
  const monthNav = tab === "month" ? (
    <div className="glass row" style={{ display: "flex", alignItems: "center", gap: 8, padding: "6px 8px", marginBottom: 0 }}>
      <span
        onClick={() => shiftFinMonth(-1)}
        aria-label="Предыдущий месяц"
        style={{ cursor: "pointer", padding: "2px 10px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
      >‹</span>
      <span style={{ ...T.h2, flex: 1, textAlign: "center", color: s.text }}>
        {formatMonth(finMonth) || finMonth}
      </span>
      {finMonth !== _nowMonthStr() && (
        <Pill s={s} onClick={() => setFinMonth(_nowMonthStr())}>Сейчас</Pill>
      )}
      <span
        onClick={() => shiftFinMonth(1)}
        aria-label="Следующий месяц"
        style={{ cursor: "pointer", padding: "2px 10px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
      >›</span>
    </div>
  ) : null;

  const shiftFinDay = (delta) => {
    const [y, m, d] = finDay.split("-").map(Number);
    const dt = new Date(y, m - 1, d + delta);  // Date сам переносит через границы месяца
    setFinDay(`${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`);
  };
  const dayNav = tab === "today" ? (
    <div className="glass row" style={{ display: "flex", alignItems: "center", gap: 8, padding: "6px 8px", marginBottom: 0 }}>
      <span
        onClick={() => shiftFinDay(-1)}
        aria-label="Предыдущий день"
        style={{ cursor: "pointer", padding: "2px 10px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
      >‹</span>
      <span style={{ ...T.h2, flex: 1, textAlign: "center", color: s.text }}>
        {formatShortDate(finDay) || finDay}
      </span>
      {finDay !== _nowDayStr() && (
        <Pill s={s} onClick={() => setFinDay(_nowDayStr())}>Сегодня</Pill>
      )}
      <span
        onClick={() => shiftFinDay(1)}
        aria-label="Следующий день"
        style={{ cursor: "pointer", padding: "2px 10px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
      >›</span>
    </div>
  ) : null;

  const tabsUi = (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
      {[
        ["today", "Сегодня"],
        ["month", "Месяц"],
        ["limits", "Лимиты"],
        ["goals", "Цели"],
        ["cushion", "Подушка"],
      ].map(([k, l]) => (
        <Pill key={k} s={s} active={tab === k} onClick={() => setTab(k)}>
          {l}
        </Pill>
      ))}
    </div>
  );

  if (loading) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="page-title">Финансы</div>
        {tabsUi}
        {monthNav}
        {dayNav}
        <Empty s={s} text="Загружаю..." />
      </div>
    );
  }
  if (error) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="page-title">Финансы</div>
        {tabsUi}
        {monthNav}
        {dayNav}
        <ErrorBox s={s} error={error} refetch={refetch} />
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="page-title">Финансы</div>
      {tabsUi}
      {monthNav}
      {dayNav}

      {tab === "today" && (() => {
        const { total, items, budget } = adaptFinanceToday(data);
        const isToday = finDay === _nowDayStr();
        return (
          <>
            <Glass s={s}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
                <div>
                  <div style={{ fontSize: 13, fontWeight: 500, opacity: 0.75, marginBottom: 4 }}>{isToday ? "Потрачено сегодня" : "Потрачено"}</div>
                  <div style={{ fontFamily: H, fontSize: fs(32), fontWeight: 500, lineHeight: 1 }}>
                    {total.toLocaleString()} <span style={{ fontSize: fs(18), fontWeight: 400 }}>₽</span>
                  </div>
                </div>
                <span style={{ fontSize: fs(36) }}>💰</span>
              </div>
            </Glass>
            {budget && (
              <Glass s={s} accent={s.acc} style={{ padding: "12px 14px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, fontWeight: 500, opacity: 0.75, marginBottom: 6 }}>
                  <span>Бюджет дня</span>
                  <span style={{ color: budget.pct > 85 ? s.red : budget.pct > 60 ? s.amber : undefined, fontWeight: 500 }}>{budget.day.toLocaleString()} ₽ · {budget.day && Number.isFinite(budget.pct) ? `${budget.pct}%` : "—"}</span>
                </div>
                <Bar s={s} pct={budget.pct} color={budget.pct > 85 ? s.red : budget.pct > 60 ? s.amber : s.acc} />
                <div style={{ fontSize: 12, opacity: 0.6, marginTop: 6 }}>
                  Потрачено {budget.spent.toLocaleString()} ₽ · осталось {budget.left.toLocaleString()} ₽
                </div>
              </Glass>
            )}
            <Glass s={s} style={{ padding: "14px 16px" }}>
              <div className="card-h">
                <span className="card-title">Транзакции</span>
                {items.length > 0 && <span className="card-meta">{items.length}</span>}
              </div>
              {items.length === 0 ? (
                <div style={{ textAlign: "center", padding: "12px 4px 4px" }}>
                  <div style={{ fontSize: fs(36), marginBottom: 6 }}>💚</div>
                  <div style={{ ...T.h2, color: s.text }}>Пока не тратила</div>
                  <div style={{ fontSize: fs(13), color: s.tM, marginTop: 4 }}>{isToday ? "Сегодня без трат — приятно." : "В этот день без трат — приятно."}</div>
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column" }}>
                  {items.map((x, i) => (
                    <div key={x.id} style={{
                      display: "flex", justifyContent: "space-between", alignItems: "center",
                      padding: "10px 0",
                      borderTop: i === 0 ? "none" : `1px solid ${s.brd}`,
                    }}>
                      <div>
                        <div style={{ fontSize: fs(16), color: s.text, fontWeight: 500 }}>{x.desc || "без описания"}</div>
                        <div style={{ fontSize: fs(13), color: s.tS, marginTop: 2 }}>{x.cat}</div>
                      </div>
                      <span style={{ fontSize: fs(17), color: s.text, fontWeight: 500, fontFamily: H }}>
                        {x.amt.toLocaleString()} ₽
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </Glass>
          </>
        );
      })()}

      {tab === "month" && (() => {
        const { inc, exp, balance, cats } = adaptFinanceMonth(data);
        const monthIso = data?.month || finMonth;
        return (
          <>
            {/* Месяц показывает monthNav выше (стрелки ‹ ›). */}
            {/* #43 v2: реальный реюз <Metric> + .hero-metrics — тот же
                компонент что блоки 0/4 ЗАДАЧИ / Nк СВОБОДНО / 🔥 N СТРИК
                на Мой день (nexus/Day.jsx). Те же шрифты, padding,
                border-radius, glass-фон, флекс-распределение. */}
            <div className="hero-metrics" style={{ marginBottom: 10 }}>
              <Metric
                s={s}
                v={inc >= 1000 ? `${Math.round(inc / 1000)}к` : inc}
                unit="₽" sub="доход" accent={s.acc}
              />
              <Metric
                s={s}
                v={exp >= 1000 ? `${Math.round(exp / 1000)}к` : exp}
                unit="₽" sub="расход"
              />
              <Metric
                s={s}
                v={`${balance >= 0 ? "+" : ""}${Math.abs(balance) >= 1000 ? Math.round(balance / 1000) + "к" : balance}`}
                unit="₽" sub="баланс"
                accent={balance >= 0 ? s.acc : s.red}
              />
            </div>
            <SectionLabel s={s}>По категориям</SectionLabel>
            {cats.length === 0 && <Empty s={s} text="За этот месяц расходов нет" />}
            {cats.map((c, i) => {
              const pct = c.pct ?? (c.limit ? Math.round((c.spent / c.limit) * 100) : 0);
              const clr = pct > 85 ? s.red : pct > 60 ? s.amber : s.acc;
              const catFull = c.raw?.full || c.raw?.emoji + " " + c.raw?.name || c.name;
              return (
                <Glass
                  key={i} s={s}
                  style={{ padding: "10px 14px", marginBottom: 4, cursor: "pointer" }}
                  onClick={() => setDrillCat({ full: catFull, display: c.name, month: monthIso })}
                >
                  <div
                    style={{
                      display: "flex", justifyContent: "space-between",
                      fontSize: fs(16), color: s.text, fontWeight: 500, marginBottom: 6,
                    }}
                  >
                    <span>{c.name}</span>
                    <span style={{ color: clr, fontWeight: 500 }}>
                      {c.spent.toLocaleString()} ₽
                    </span>
                  </div>
                  {c.limit != null && <Bar s={s} pct={pct} color={clr} />}
                </Glass>
              );
            })}
          </>
        );
      })()}

      {tab === "limits" && (() => {
        const cats = adaptFinanceLimits(data);
        return (
          <>
            {cats.length === 0 && <Empty s={s} text="Нет активных лимитов" />}
            {cats.map((c, i) => {
              const clr = c.zone === "red" ? s.red : c.zone === "yellow" ? s.amber : s.acc;
              const catFull = c.raw?.full || (c.raw?.emoji ? `${c.raw.emoji} ${c.raw?.name || ""}`.trim() : c.name);
              const monthIso = data?.month || new Date().toISOString().slice(0, 7);
              return (
                <Glass
                  key={i} s={s}
                  style={{ padding: "10px 14px", marginBottom: 4, cursor: "pointer" }}
                  onClick={() => setDrillCat({ full: catFull, display: c.name, month: monthIso })}
                >
                  <div
                    style={{
                      display: "flex", justifyContent: "space-between",
                      fontSize: fs(16), color: s.text, fontWeight: 500, marginBottom: 6,
                    }}
                  >
                    <span>{c.name}</span>
                    <span style={{ color: clr, fontWeight: 500 }}>{c.pct}%</span>
                  </div>
                  <Bar s={s} pct={c.pct} color={clr} />
                  <div style={{ fontSize: fs(13), color: s.tS, marginTop: 5 }}>
                    {c.spent.toLocaleString()} ₽ / {c.limit.toLocaleString()} ₽
                  </div>
                </Glass>
              );
            })}
          </>
        );
      })()}

      {tab === "goals" && (() => {
        const { debts, debtsIncoming, goals, closedDebts, closedGoals } = adaptFinanceGoals(data);
        const fmtClosed = (iso) => {
          if (!iso) return "";
          const [y, m, d] = iso.split("-");
          const months = ["янв","фев","мар","апр","мая","июня","июля","авг","сен","окт","ноя","дек"];
          return `${parseInt(d,10)} ${months[parseInt(m,10)-1] || m} ${y}`;
        };
        return (
          <>
            <SectionLabel s={s}>Долги</SectionLabel>
            {debts.length === 0 && <Empty s={s} text="Долгов нет 🌿" />}
            {debts.map((d, i) => (
              <Glass
                key={i} s={s} accent={s.amber}
                style={{ padding: "10px 14px", marginBottom: 4, cursor: "pointer" }}
                onClick={() => setDrillDebt(d)}
              >
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ fontSize: fs(16), color: s.text, fontWeight: 500 }}>{d.n}</span>
                  <span style={{ fontSize: fs(16), color: s.red, fontWeight: 500, fontFamily: H }}>
                    {d.left.toLocaleString()} ₽
                  </span>
                </div>
                <div style={{ fontSize: fs(13), color: s.tS, marginTop: 3 }}>
                  {d.by && d.by !== "—" ? `до ${d.by}` : "без срока"}
                  {d.monthly > 0 ? ` · ${d.monthly.toLocaleString()} ₽/мес` : ""}
                </div>
                {d.total > 0 && (
                  <div style={{ marginTop: 6 }}>
                    <Bar s={s} pct={(1 - d.left / d.total) * 100} color={s.amber} />
                  </div>
                )}
              </Glass>
            ))}

            {/* #123: kind=they_owe — актив, не влияет на бюджет */}
            {debtsIncoming.length > 0 && (
              <>
                <SectionLabel s={s}>Мне должны</SectionLabel>
                {debtsIncoming.map((d, i) => (
                  <Glass
                    key={`in${i}`} s={s}
                    style={{ padding: "10px 14px", marginBottom: 4, cursor: "pointer" }}
                    onClick={() => setDrillDebt(d)}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span style={{ fontSize: fs(16), color: s.text, fontWeight: 500 }}>{d.n}</span>
                      <span style={{ fontSize: fs(16), color: s.acc, fontWeight: 500, fontFamily: H }}>
                        {d.total.toLocaleString()} ₽
                      </span>
                    </div>
                    <div style={{ fontSize: fs(13), color: s.tS, marginTop: 3 }}>
                      {d.by && d.by !== "—" ? `до ${d.by}` : "без срока"}
                    </div>
                  </Glass>
                ))}
              </>
            )}

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <SectionLabel s={s}>Цели</SectionLabel>
              <Pill s={s} onClick={() => setDrillGoal({})}>+ цель</Pill>
            </div>
            {goals.length === 0 && <Empty s={s} text="Целей пока нет" />}
            {goals.map((g, i) => (
              <Glass
                key={g.id || i} s={s}
                style={{ padding: "10px 14px", marginBottom: 4, cursor: "pointer" }}
                onClick={() => setDrillGoal(g)}
              >
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ fontSize: fs(16), color: s.text, fontWeight: 500 }}>{g.n}</span>
                  <span style={{ fontSize: fs(16), color: s.acc, fontWeight: 500 }}>
                    {g.s > 0 ? `${g.s.toLocaleString()} / ` : ""}{g.t.toLocaleString()} ₽
                  </span>
                </div>
                <div style={{ fontSize: fs(13), color: s.tS, marginTop: 3 }}>
                  {g.monthly > 0 ? `откладываю ${g.monthly.toLocaleString()} ₽/мес` : `после ${g.after}`}
                </div>
                {g.s > 0 && g.t > 0 && (
                  <div style={{ marginTop: 6 }}>
                    <Bar s={s} pct={Math.min(100, (g.s / g.t) * 100)} color={s.acc} />
                  </div>
                )}
              </Glass>
            ))}
            {(closedDebts.length > 0 || closedGoals.length > 0) && (
              <>
                <SectionLabel s={s}>Закрытые</SectionLabel>
                {closedDebts.map((d, i) => (
                  <Glass key={`cd${i}`} s={s} style={{ padding: "10px 14px", marginBottom: 4, opacity: 0.75 }}>
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span style={{ fontSize: fs(15), color: s.text, fontWeight: 500 }}>📋 {d.n}</span>
                      <span style={{ fontSize: fs(14), color: s.tS, fontFamily: H }}>{d.total.toLocaleString()} ₽</span>
                    </div>
                    <div style={{ fontSize: fs(12), color: s.tS, marginTop: 3 }}>
                      закрыт{d.closedAt ? ` · ${fmtClosed(d.closedAt)}` : ""}
                    </div>
                  </Glass>
                ))}
                {closedGoals.map((g, i) => (
                  <Glass key={`cg${i}`} s={s} style={{ padding: "10px 14px", marginBottom: 4, opacity: 0.75 }}>
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span style={{ fontSize: fs(15), color: s.text, fontWeight: 500 }}>
                        {g.status === "achieved" ? "🎉" : "🎯"} {g.n}
                      </span>
                      <span style={{ fontSize: fs(14), color: s.tS, fontFamily: H }}>{g.t.toLocaleString()} ₽</span>
                    </div>
                    <div style={{ fontSize: fs(12), color: s.tS, marginTop: 3 }}>
                      {/* #205: goals.status — achieved (накопили/купили) vs dropped (убрали) */}
                      {g.status === "achieved" ? "достигнута" : "убрана"}{g.closedAt ? ` · ${fmtClosed(g.closedAt)}` : ""}
                    </div>
                  </Glass>
                ))}
              </>
            )}
          </>
        );
      })()}

      {tab === "cushion" && <CushionScreen s={s} data={data} refetch={refetch} />}

      {/* wave6.1.2: drill-down sheet для категорий */}
      <Sheet
        s={s}
        open={!!drillCat}
        onClose={() => setDrillCat(null)}
        title={drillCat ? `${drillCat.display} · ${formatMonth(drillCat.month)}` : ""}
      >
        {drillCat && <CategoryDrillSheet s={s} cat={drillCat.full} month={drillCat.month} />}
      </Sheet>

      {/* wave8.51: drill-down sheet для долгов — график + заметка + погашение (#123) */}
      <Sheet
        s={s}
        open={!!drillDebt}
        onClose={() => setDrillDebt(null)}
        title={drillDebt ? drillDebt.n : ""}
      >
        {drillDebt && (
          <DebtDrillSheet
            s={s}
            debt={drillDebt}
            onDone={() => { setDrillDebt(null); refetch(); }}
          />
        )}
      </Sheet>

      {/* #44: детали цели + правка (name / target / взнос) + закрыть */}
      <Sheet
        s={s}
        open={!!drillGoal}
        onClose={() => setDrillGoal(null)}
        title={drillGoal && drillGoal.n ? drillGoal.n : "Новая цель"}
      >
        {drillGoal && (
          <GoalDrillSheet
            s={s}
            goal={drillGoal.n ? drillGoal : null}
            onDone={() => { setDrillGoal(null); refetch(); }}
          />
        )}
      </Sheet>
    </div>
  );
}

function GoalDrillSheet({ s, goal, onDone }) {
  const isNew = !goal;
  const [name, setName] = useState(goal?.n || "");
  const [target, setTarget] = useState(goal ? String(goal.t || "") : "");
  const [monthly, setMonthly] = useState(goal ? String(goal.monthly || "") : "");
  const [contrib, setContrib] = useState("");
  const [busy, setBusy] = useState(null);
  const [err, setErr] = useState("");

  const tNum = parseInt((target || "").replace(/\s/g, ""), 10) || 0;
  const mNum = parseInt((monthly || "").replace(/\s/g, ""), 10) || 0;
  const cNum = parseInt((contrib || "").replace(/\s/g, ""), 10) || 0;
  const valid = name.trim().length > 0 && tNum > 0;
  const eta = goal?.after && goal.monthly > 0 ? goal.after : null;
  const saved = goal?.s || 0;
  const pct = goal && goal.t > 0 ? Math.min(100, Math.round((saved / goal.t) * 100)) : 0;

  const save = async () => {
    if (!valid || busy) return;
    setBusy("save"); setErr("");
    try {
      await apiPost("/api/finance/goal", {
        name: name.trim(), target: tNum, monthly: mNum,
        prev_name: goal?.n || null,
      });
      onDone();
    } catch (e) {
      setErr(e.message || "не получилось");
    } finally { setBusy(null); }
  };

  const close = async (achieved) => {
    if (busy || !goal?.n) return;
    setBusy(achieved ? "ach" : "drop"); setErr("");
    try {
      await apiPost("/api/finance/goal/close", { name: goal.n, achieved });
      onDone();
    } catch (e) {
      setErr(e.message || "не получилось");
    } finally { setBusy(null); }
  };

  const contribute = async () => {
    if (cNum <= 0 || busy || !goal?.n) return;
    setBusy("contrib"); setErr("");
    try {
      await apiPost("/api/finance/goal/contribute", { name: goal.n, amount: cNum });
      onDone();
    } catch (e) {
      setErr(e.message || "не получилось");
    } finally { setBusy(null); }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {!isNew && (
        <Glass s={s} accent={s.acc} style={{ padding: "12px 14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
            <span style={{ fontSize: fs(13), color: s.acc }}>Накоплено</span>
            <span style={{ fontSize: fs(18), color: s.acc, fontWeight: 600, fontFamily: H }}>
              {saved.toLocaleString()} / {(goal.t || 0).toLocaleString()} ₽
            </span>
          </div>
          {goal.t > 0 && (
            <div style={{ marginTop: 6 }}><Bar s={s} pct={pct} color={s.acc} /></div>
          )}
          <div style={{ display: "flex", justifyContent: "space-between", marginTop: 6, fontSize: fs(13), color: s.tS }}>
            <span>Взнос</span>
            <span style={{ color: s.text }}>{goal.monthly > 0 ? `${goal.monthly.toLocaleString()} ₽/мес` : "не задан"}</span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", marginTop: 4, fontSize: fs(13), color: s.tS }}>
            <span>Готово</span>
            <span style={{ color: s.text }}>{eta ? eta.replace(/^~/, "≈ ") : `после ${goal.after}`}</span>
          </div>
        </Glass>
      )}

      {!isNew && (
        <div style={{ display: "flex", gap: 8 }}>
          <div style={{ flex: 1 }}>
            <Input s={s} value={contrib} onChange={setContrib} placeholder="Внести в накопление, ₽" type="number" inputMode="numeric" />
          </div>
          <div
            onClick={() => !busy && cNum > 0 && contribute()}
            style={{
              padding: "10px 16px", borderRadius: 10, fontSize: fs(13), fontWeight: 500,
              background: `${s.acc}1f`, border: `1px solid ${s.acc}55`, color: s.acc,
              cursor: (busy || cNum <= 0) ? "not-allowed" : "pointer", opacity: cNum > 0 ? 1 : 0.5,
              display: "flex", alignItems: "center",
            }}
          >{busy === "contrib" ? "…" : "Внести"}</div>
        </div>
      )}

      <div style={{ fontSize: fs(11), color: s.tS }}>Название</div>
      <Input s={s} value={name} onChange={setName} placeholder="напр. Ноутбук" />
      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>Сумма, ₽</div>
          <Input s={s} value={target} onChange={setTarget} placeholder="200000" type="number" inputMode="numeric" />
        </div>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>Взнос ₽/мес</div>
          <Input s={s} value={monthly} onChange={setMonthly} placeholder="0" type="number" inputMode="numeric" />
        </div>
      </div>

      {err && <div style={{ fontSize: fs(12), color: s.red }}>{err}</div>}

      <SubmitBtn
        s={s}
        disabled={!valid || !!busy}
        label={busy === "save" ? "Сохраняю..." : (isNew ? "Создать цель" : "Сохранить")}
        onClick={save}
      />

      {!isNew && (
        <div style={{ display: "flex", gap: 8, marginTop: 4 }}>
          <div
            onClick={() => !busy && close(true)}
            style={{
              flex: 1, textAlign: "center", padding: "10px", borderRadius: 10,
              background: `${s.acc}1f`, border: `1px solid ${s.acc}55`, color: s.acc,
              cursor: busy ? "not-allowed" : "pointer", fontSize: fs(13), fontWeight: 500,
            }}
          >{busy === "ach" ? "…" : "🎉 Достигнута"}</div>
          <div
            onClick={() => !busy && close(false)}
            style={{
              flex: 1, textAlign: "center", padding: "10px", borderRadius: 10,
              background: `${s.red}1f`, border: `1px solid ${s.red}55`, color: s.red,
              cursor: busy ? "not-allowed" : "pointer", fontSize: fs(13), fontWeight: 500,
            }}
          >{busy === "drop" ? "…" : "Убрать"}</div>
        </div>
      )}
    </div>
  );
}

function DebtDrillSheet({ s, debt, onDone }) {
  const sched = debt.schedule || [];
  const incoming = debt.kind === "they_owe";  // #123: «мне должны»
  const [pay, setPay] = useState("");
  const [busy, setBusy] = useState(null);
  const [err, setErr] = useState("");
  const [overpaid, setOverpaid] = useState(0);  // #123: переплата — куда деть?

  const payNum = parseInt((pay || "").replace(/\s/g, ""), 10) || 0;

  const submitPayment = async () => {
    if (payNum <= 0 || busy) return;
    setBusy("pay"); setErr("");
    try {
      const res = await apiPost("/api/finance/debt", {
        name: debt.n, amount: payNum,
        direction: incoming ? "received" : "repaid",
      });
      // Переплата: только для «вернула свой долг» предлагаем в подушку.
      if (!incoming && res && res.overpaid > 0) {
        setOverpaid(res.overpaid);
        setBusy(null);
        return;
      }
      onDone && onDone();
    } catch (e) { setErr(e.message || "не получилось"); }
    finally { setBusy(null); }
  };

  const routeOverpaid = async (toCushion) => {
    if (busy) return;
    setBusy("over");
    try {
      if (toCushion) {
        await apiPost("/api/finance/cushion/deposit", {
          amount: overpaid, source: "debt_overpaid", note: "переплата по долгу",
        });
      }
      onDone && onDone();
    } catch (e) { setErr(e.message || "не получилось"); setBusy(null); }
  };

  const closeFully = async () => {
    if (busy) return;
    setBusy("close"); setErr("");
    try {
      await apiPost("/api/finance/debt/close", {
        name: debt.n, kind: debt.kind || "i_owe",
      });
      onDone && onDone();
    } catch (e) { setErr(e.message || "не получилось"); }
    finally { setBusy(null); }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Glass s={s} accent={incoming ? s.acc : s.amber} style={{ padding: "12px 14px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
          <span style={{ fontSize: fs(13), color: s.acc }}>{incoming ? "Мне должны" : "Сумма долга"}</span>
          <span style={{ fontSize: fs(18), color: incoming ? s.acc : s.red, fontWeight: 600, fontFamily: H }}>
            {(debt.total || 0).toLocaleString()} ₽
          </span>
        </div>
        {debt.takenAt && (
          <div style={{ display: "flex", justifyContent: "space-between", marginTop: 6, fontSize: fs(13), color: s.tS }}>
            <span>Взят</span><span style={{ color: s.text }}>{formatDate(debt.takenAt, "full")}</span>
          </div>
        )}
        <div style={{ display: "flex", justifyContent: "space-between", marginTop: 6, fontSize: fs(13), color: s.tS }}>
          <span>Срок</span><span style={{ color: s.text }}>{debt.by && debt.by !== "—" ? debt.by : "—"}</span>
        </div>
        {debt.monthly > 0 && (
          <div style={{ display: "flex", justifyContent: "space-between", marginTop: 4, fontSize: fs(13), color: s.tS }}>
            <span>Платёж</span><span style={{ color: s.text }}>{debt.monthly.toLocaleString()} ₽/мес</span>
          </div>
        )}
      </Glass>

      {sched.length > 0 ? (
        <>
          <SectionLabel s={s}>График выплат</SectionLabel>
          <Glass s={s} style={{ padding: "10px 14px" }}>
            {sched.map((row, i) => (
              <div
                key={i}
                style={{
                  display: "flex", justifyContent: "space-between",
                  fontSize: fs(13), color: s.text, padding: "4px 0",
                  borderTop: i === 0 ? "none" : `1px solid ${s.brd}`,
                }}
              >
                <span style={{ color: s.tS }}>{row.month}</span>
                <span style={{ fontFamily: H }}>{row.amount.toLocaleString()} ₽</span>
              </div>
            ))}
          </Glass>
        </>
      ) : (
        <Empty s={s} chill text="График не задан — нет ежемесячного платежа" />
      )}

      {debt.note && (
        <>
          <SectionLabel s={s}>Заметка</SectionLabel>
          <Glass s={s} style={{ padding: "10px 14px", fontSize: fs(13), color: s.text }}>
            {debt.note}
          </Glass>
        </>
      )}

      {/* #123: переплата — долг закрыт, остаток не потерян */}
      {overpaid > 0 && (
        <Glass s={s} accent={s.acc} style={{ padding: "12px 14px" }}>
          <div style={{ fontSize: fs(13), color: s.text, marginBottom: 8 }}>
            Долг закрыт. Переплата <b>{overpaid.toLocaleString()} ₽</b> — что с ней?
          </div>
          {err && <div style={{ fontSize: fs(12), color: s.red, marginBottom: 6 }}>{err}</div>}
          <div style={{ display: "flex", gap: 8 }}>
            <div
              onClick={() => !busy && routeOverpaid(true)}
              style={{
                flex: 1, textAlign: "center", padding: "10px", borderRadius: 10, fontSize: fs(13), fontWeight: 500,
                background: `${s.acc}1f`, border: `1px solid ${s.acc}55`, color: s.acc,
                cursor: busy ? "not-allowed" : "pointer",
              }}
            >{busy === "over" ? "…" : "🛡 В подушку"}</div>
            <div
              onClick={() => !busy && routeOverpaid(false)}
              style={{
                flex: 1, textAlign: "center", padding: "10px", borderRadius: 10, fontSize: fs(13), fontWeight: 500,
                background: s.card, border: `1px solid ${s.brd}`, color: s.tS,
                cursor: busy ? "not-allowed" : "pointer",
              }}
            >Оставить</div>
          </div>
        </Glass>
      )}

      {/* #123: погашение — частичное или целиком */}
      {overpaid === 0 && (<>
      <SectionLabel s={s}>{incoming ? "Мне вернули" : "Погашение"}</SectionLabel>
      {err && <div style={{ fontSize: fs(12), color: s.red }}>{err}</div>}
      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}>
          <Input s={s} value={pay} onChange={setPay} placeholder="Сумма платежа, ₽" type="number" inputMode="numeric" />
        </div>
        <div
          onClick={() => !busy && payNum > 0 && submitPayment()}
          style={{
            padding: "10px 16px", borderRadius: 10, fontSize: fs(13), fontWeight: 500,
            background: `${s.acc}1f`, border: `1px solid ${s.acc}55`, color: s.acc,
            cursor: (busy || payNum <= 0) ? "not-allowed" : "pointer", opacity: payNum > 0 ? 1 : 0.5,
            display: "flex", alignItems: "center",
          }}
        >{busy === "pay" ? "…" : "Внести"}</div>
      </div>
      <div
        onClick={() => !busy && closeFully()}
        style={{
          textAlign: "center", padding: "10px", borderRadius: 10, fontSize: fs(13), fontWeight: 500,
          background: `${s.red}1f`, border: `1px solid ${s.red}55`, color: s.red,
          cursor: busy ? "not-allowed" : "pointer",
        }}
      >{busy === "close" ? "…" : (incoming ? "Закрыть (вернули всё)" : "Закрыть долг")}</div>
      </>)}
    </div>
  );
}

function CushionScreen({ s, data, refetch }) {
  const { balance, target, planned, txs } = adaptFinanceCushion(data);
  const [editing, setEditing] = useState(false);
  const [tgt, setTgt] = useState(target ? String(Math.round(target)) : "");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const pct = target > 0 ? Math.min(100, Math.round((balance / target) * 100)) : 0;

  const toggleEdit = () => {
    setErr("");
    setEditing((v) => !v);
  };

  const save = async () => {
    const raw = tgt.trim();
    // пусто = снять цель (это осмысленно). Иначе — только положительное число.
    if (raw !== "") {
      const val = Number(raw);
      if (!Number.isFinite(val) || val <= 0) {
        setErr("цель должна быть больше 0");
        return;
      }
    }
    setErr("");
    setSaving(true);
    try {
      const val = Number(raw);
      await apiPost("/api/finance/cushion/target", {
        target: raw !== "" && val > 0 ? Math.round(val) : null,
      });
      setEditing(false);
      refetch();
    } catch (_) {
      setErr("не удалось сохранить, попробуй ещё раз");
    } finally {
      setSaving(false);
    }
  };

  const kfmt = (n) => (Math.abs(n) >= 1000 ? `${Math.round(n / 1000)}к` : Math.round(n));
  const remaining = target > 0 ? Math.max(0, target - balance) : 0;

  return (
    <>
      <SectionLabel s={s}>Подушка</SectionLabel>

      {/* Три плашки БАЛАНС/ЦЕЛЬ/ОСТАЛОСЬ — единственный источник цифр,
          тот же компонент что ДОХОД/РАСХОД/БАЛАНС во вкладке «Месяц». */}
      <div className="hero-metrics" style={{ marginBottom: 10 }}>
        <Metric s={s} v={kfmt(balance)} unit="₽" sub="баланс" accent={s.acc} />
        <Metric s={s} v={target > 0 ? kfmt(target) : "—"} unit={target > 0 ? "₽" : undefined} sub="цель" />
        <Metric s={s} v={target > 0 ? kfmt(remaining) : "—"} unit={target > 0 ? "₽" : undefined} sub="осталось" accent={s.amber} />
      </div>

      {target > 0 && (
        <Glass s={s} style={{ padding: "12px 14px", marginBottom: 8 }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, fontWeight: 500, opacity: 0.75, marginBottom: 6 }}>
            <span>Прогресс до цели</span>
            <span style={{ fontWeight: 500 }}>{pct}%</span>
          </div>
          <Bar s={s} pct={pct} color={s.acc} />
        </Glass>
      )}

      {planned > 0 && (
        <div style={{ fontSize: 12, opacity: 0.6, marginBottom: 8 }}>
          план прошлого периода: +{Math.round(planned).toLocaleString()} ₽ (20% дохода)
        </div>
      )}

      {!editing && (
        <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 6 }}>
          <Pill s={s} onClick={toggleEdit}>изменить цель</Pill>
        </div>
      )}
      {editing && (
        <Glass s={s} style={{ padding: "10px 14px", marginBottom: 8 }}>
          <Input
            s={s} value={tgt} onChange={(v) => { setTgt(v); if (err) setErr(""); }}
            placeholder="Цель, ₽ (пусто — снять)"
            type="number" step="1000" min="0" inputMode="numeric"
          />
          {err && (
            <div style={{ fontSize: fs(12), color: s.red, marginTop: 6 }}>{err}</div>
          )}
          <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
            <Pill s={s} active onClick={saving ? undefined : save}>
              {saving ? "Сохраняю…" : "Сохранить"}
            </Pill>
            <Pill s={s} onClick={toggleEdit}>отмена</Pill>
          </div>
        </Glass>
      )}

      <SectionLabel s={s}>История подушки</SectionLabel>
      {txs.length === 0 && <Empty s={s} text="Записей пока нет" />}
      {txs.map((t, i) => (
        <Glass key={i} s={s} style={{ padding: "10px 14px", marginBottom: 4 }}>
          <div style={{ display: "flex", justifyContent: "space-between" }}>
            <span style={{ fontSize: fs(15), color: s.text, fontWeight: 500 }}>
              {t.amount > 0 ? "+" : ""}{Math.round(t.amount).toLocaleString()} ₽
            </span>
            <span style={{ fontSize: fs(13), color: s.tS, fontFamily: H }}>{fmtDate(t.date)}</span>
          </div>
          <div style={{ fontSize: fs(12), color: s.tS, marginTop: 3 }}>
            {t.sourceLabel}
            {t.note ? ` · ${t.note}` : ""}
          </div>
        </Glass>
      ))}
    </>
  );
}

function CategoryDrillSheet({ s, cat, month }) {
  const path = `/api/finance/category?cat=${encodeURIComponent(cat)}&month=${month}`;
  const { data, loading, error, refetch } = useApi(path, [cat, month]);
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const items = data?.items || [];
  const byDesc = data?.by_desc || [];
  const showSummary = byDesc.length >= 2;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {/* wave8.50: краткая сводка перед списком трат — группировка по описанию */}
      {showSummary && (
        <Glass s={s} style={{ padding: "10px 14px", marginBottom: 4 }}>
          <div
            style={{
              display: "flex", justifyContent: "space-between",
              fontSize: fs(13), color: s.text, fontWeight: 600,
              borderBottom: `1px solid ${s.brd}`, paddingBottom: 6, marginBottom: 6,
            }}
          >
            <span>Всего</span>
            <span>{(data?.total || 0).toLocaleString()} ₽ · {data?.count || 0} шт.</span>
          </div>
          {byDesc.map((b, i) => (
            <div
              key={i}
              style={{
                display: "flex", justifyContent: "space-between",
                fontSize: fs(13), color: s.tS, padding: "2px 0",
              }}
            >
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", marginRight: 8 }}>
                {b.name}
              </span>
              <span style={{ color: s.text, fontFamily: H, flexShrink: 0 }}>
                {b.amount.toLocaleString()} ₽
              </span>
            </div>
          ))}
        </Glass>
      )}
      {!showSummary && (
        <div style={{ fontSize: fs(13), color: s.tS, marginBottom: 4 }}>
          Всего: <span style={{ color: s.text, fontWeight: 500 }}>{(data?.total || 0).toLocaleString()} ₽</span> · {data?.count || 0} шт.
        </div>
      )}
      {items.length === 0 && <Empty s={s} emoji="🌿" title="Пусто" text="Тут трат нет." />}
      {items.map((it) => (
        <Glass key={it.id} s={s} style={{ padding: "10px 14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
            <span style={{ fontSize: fs(16), color: s.text, fontWeight: 500 }}>{it.desc || "—"}</span>
            <span style={{ fontSize: fs(16), color: s.text, fontWeight: 500, fontFamily: H }}>
              {it.amount.toLocaleString()} ₽
            </span>
          </div>
          <div style={{ fontSize: fs(13), color: s.tS, marginTop: 3 }}>{formatDate(it.date)}</div>
        </Glass>
      ))}
    </div>
  );
}
