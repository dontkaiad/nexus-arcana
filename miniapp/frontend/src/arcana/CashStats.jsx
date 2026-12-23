// Arcana: cash register and statistics sheets.
import { ErrorBox } from '../ui/primitives.jsx'
import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "../hooks/useApi";
import { H, T, fs } from "../theme.js";
import { plural } from "../helpers.js";
import { Bar, Empty, Glass } from "../ui/primitives.jsx";
import { Input, SubmitBtn } from "../ui/forms.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// ARCANA — Accuracy bottom sheet
// ═══════════════════════════════════════════════════════════════

export function CashSheet({ s, pnl, onClose, onPaid }) {
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [warn, setWarn] = useState(null);
  const idemKeyRef = useRef(null);
  const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";

  if (!pnl) return null;

  const submit = async (force = false) => {
    const a = parseFloat(amount);
    if (!a || a <= 0) return;
    if (!idemKeyRef.current) idemKeyRef.current = crypto.randomUUID();
    setBusy(true); setWarn(null);
    try {
      const r = await fetch("/api/arcana/finance/pay_salary", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Init-Data": initData,
          "Idempotency-Key": idemKeyRef.current,
        },
        body: JSON.stringify({ amount: a, force }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) { notify("Не получилось: " + (data.detail || r.status)); return; }
      if (data.ok === false && data.warning === "low_cash") {
        setWarn(data.message || "В кассе меньше суммы. Всё равно?");
        return;
      }
      idemKeyRef.current = null;
      try { window.Telegram?.WebApp?.HapticFeedback?.notificationOccurred?.("success"); } catch (_) {}
      onPaid?.();
    } catch (e) { notify("Ошибка: " + e.message); }
    finally { setBusy(false); }
  };

  const inc = pnl.income_breakdown || {};
  return createPortal((
    <>
      <div className="acc-sheet-overlay" onClick={onClose} />
      <div className="acc-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="acc-grip" />
        <div className="card-h">
          <span className="card-title" style={{ fontSize: 22 }}>🏦 Касса · {pnl.period?.month}/{pnl.period?.year}</span>
        </div>
        <div style={{ fontSize: fs(28), fontFamily: H, fontWeight: 500, marginTop: 4 }}>
          {(pnl.cash_balance ?? 0).toLocaleString()}₽
        </div>
        <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 14 }}>остаток</div>

        <div style={{ ...T.sub, marginBottom: 4 }}>📥 Доход: {(pnl.income_month ?? 0).toLocaleString()}₽</div>
        <div style={{ fontSize: fs(12), color: s.tS, marginBottom: 8, lineHeight: 1.5 }}>
          {inc.sessions?.amount > 0 && <div>Сеансы: {inc.sessions.amount.toLocaleString()}₽ ({inc.sessions.count} шт)</div>}
          {inc.rituals?.amount > 0 && <div>Ритуалы: {inc.rituals.amount.toLocaleString()}₽ ({inc.rituals.count} шт)</div>}
        </div>
        <div style={{ ...T.sub, marginBottom: 4 }}>📤 Расход: {(pnl.expenses_month ?? 0).toLocaleString()}₽</div>
        <div style={{ fontSize: fs(12), color: s.tS, marginBottom: 8, lineHeight: 1.5 }}>
          {(pnl.expenses_by_category || []).map((c, i) => (
            <div key={i}>{c.name}: {c.amount.toLocaleString()}₽</div>
          ))}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, marginTop: 8 }}>
          <Glass s={s} style={{ padding: "10px 12px" }}>
            <div style={{ fontSize: fs(10), color: s.tS }}>Прибыль месяца</div>
            <div style={{ fontSize: fs(16), fontFamily: H, color: pnl.profit_month >= 0 ? s.acc : s.red }}>
              {pnl.profit_month.toLocaleString()}₽
            </div>
          </Glass>
          <Glass s={s} style={{ padding: "10px 12px" }}>
            <div style={{ fontSize: fs(10), color: s.tS }}>Выплачено себе (мес)</div>
            <div style={{ fontSize: fs(16), fontFamily: H }}>
              {(pnl.salary_month ?? 0).toLocaleString()}₽
            </div>
          </Glass>
        </div>
        {(pnl.debt_money > 0 || pnl.barter_open_count > 0) && (
          <div style={{ fontSize: fs(12), color: s.tS, marginTop: 10 }}>
            📋 Должны: {[
              pnl.debt_money > 0 && `${pnl.debt_money.toLocaleString()}₽`,
              pnl.barter_open_count > 0 && `${pnl.barter_open_count} бартер`,
            ].filter(Boolean).join(" + ")}
          </div>
        )}

        <div style={{ marginTop: 14, fontSize: fs(11), color: s.tS }}>💸 Выплатить себе</div>
        <Input s={s} value={amount} onChange={setAmount} placeholder="20000" type="number" />
        {warn && <div style={{ fontSize: fs(12), color: s.amber, marginTop: 8 }}>{warn}</div>}
        <SubmitBtn
          s={s}
          disabled={!amount || busy}
          label={busy ? "Выплачиваю..." : (warn ? "Всё равно выплатить" : "💸 Выплатить")}
          onClick={() => submit(!!warn)}
        />
      </div>
    </>
  ), document.body);
}

export function StatsSheet({ s, onClose }) {
  const [scope, setScope] = useState("all");
  const [openMonth, setOpenMonth] = useState(null);
  const { data, loading, error, refetch } = useApi("/api/arcana/stats");

  const pct = data?.[`accuracy_pct_${scope === "all" ? "overall" : scope}`] ?? 0;
  const breakdown = data?.[`breakdown_${scope === "all" ? "overall" : scope}`]
    || { yes: 0, half: 0, no: 0 };
  const total = breakdown.yes + breakdown.half + breakdown.no;
  const pendingS = data?.pending_sessions_count ?? 0;
  const pendingR = data?.pending_rituals_count ?? 0;
  const pendingTotal = pendingS + pendingR;
  const months = data?.by_month || [];
  const cats = data?.by_category || [];
  const avgS = data?.avg_check_delay_sessions_days;
  const avgR = data?.avg_check_delay_rituals_days;
  const byClientType = data?.by_client_type || {};
  const byPaymentSource = data?.by_payment_source || {};

  return createPortal((
    <>
      <div className="acc-sheet-overlay" onClick={onClose} />
      <div className="acc-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="acc-grip" />
        <div className="card-h">
          <span className="card-title" style={{ fontSize: 22 }}>Статистика практики</span>
          <span className="card-meta">за всё время</span>
        </div>
        <div className="acc-tabs">
          {[["all", "Всё"], ["sessions", "🃏 Расклады"], ["rituals", "🕯 Ритуалы"]].map(([k, l]) => (
            <div key={k} className={`acc-tab${scope === k ? " active" : ""}`} onClick={() => setScope(k)}>{l}</div>
          ))}
        </div>
        {loading ? (
          <Empty s={s} text="Загружаю..." />
        ) : (
          <>
            <div className="acc-big">{pct}%</div>
            <div className="acc-big-sub">{total} проверено</div>
            <div className="acc-break">
              <div className="acc-break-cell yes"><div className="v">{breakdown.yes}</div><div className="l">✅ да</div></div>
              <div className="acc-break-cell half"><div className="v">{breakdown.half}</div><div className="l">〰️ част.</div></div>
              <div className="acc-break-cell no"><div className="v">{breakdown.no}</div><div className="l">❌ нет</div></div>
            </div>

            {pendingTotal > 0 && (
              <div className="glass" style={{ padding: "12px 14px", marginTop: 14 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                  <span style={{ fontSize: 14 }}>⏳</span>
                  <span style={{ fontFamily: "var(--f-display)", fontStyle: "italic", fontSize: 16 }}>
                    Ждут вердикта
                  </span>
                </div>
                <div style={{ fontSize: 13, opacity: 0.8, lineHeight: 1.5 }}>
                  {pendingS > 0 && (
                    <div>🃏 {pendingS} {plural(pendingS, "расклад", "расклада", "раскладов")}</div>
                  )}
                  {pendingR > 0 && (
                    <div>🕯 {pendingR} {plural(pendingR, "ритуал", "ритуала", "ритуалов")}</div>
                  )}
                </div>
                <div style={{ fontSize: 11, opacity: 0.55, marginTop: 8, fontStyle: "italic" }}>
                  Открой в Раскладах или Ритуалах чтобы поставить вердикт →
                </div>
              </div>
            )}

            {months.length > 0 && (
              <div className="glass" style={{ padding: "12px 14px", marginTop: 10 }}>
                <div className="card-h">
                  <span className="card-title">По месяцам</span>
                </div>
                {months.map((m) => {
                  const isOpen = openMonth === m.month;
                  const showSess = scope !== "rituals";
                  const showRit = scope !== "sessions";
                  const total = (showSess ? m.sessions_total : 0) + (showRit ? m.rituals_total : 0);
                  if (total === 0) return null;
                  const checked = (showSess ? m.sessions_checked : 0) + (showRit ? m.rituals_checked : 0);
                  const pctVal = checked
                    ? Math.round(((showSess ? m.sessions_pct * m.sessions_checked : 0)
                                 + (showRit ? m.rituals_pct * m.rituals_checked : 0)) / checked)
                    : 0;
                  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  return (
                    <div key={m.month}
                         onClick={() => setOpenMonth(isOpen ? null : m.month)}
                         style={{ cursor: "pointer", padding: "8px 0", borderBottom: `1px solid ${s.brd}` }}>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                        <span style={{ fontWeight: 500 }}>{m.label}</span>
                        <span style={{ color: s.acc }}>
                          {pctVal}%
                          {showSess && m.sessions_total > 0 && ` · ${m.sessions_total} трип.`}
                          {showRit && m.rituals_total > 0 && ` · ${m.rituals_total} рит.`}
                        </span>
                      </div>
                      <Bar s={s} pct={pctVal} color={s.acc} />
                      {isOpen && (
                        <div style={{ marginTop: 6, fontSize: 11, color: s.tM, display: "flex", gap: 12 }}>
                          {showSess && (
                            <span>🃏 ✅{m.sessions_yes} 〰️{m.sessions_half} ❌{m.sessions_no}</span>
                          )}
                          {showRit && (
                            <span>🕯 ✅{m.rituals_yes} 〰️{m.rituals_half} ❌{m.rituals_no}</span>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {cats.length > 0 && scope !== "rituals" && (
              <div className="glass" style={{ padding: "12px 14px", marginTop: 10 }}>
                <div className="card-h">
                  <span className="card-title">По темам сессий</span>
                </div>
                {cats.map((c) => (
                  <div key={c.category} style={{ padding: "6px 0" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                      <span>{c.category}</span>
                      <span style={{ color: s.tM }}>
                        {c.total} трип. · {c.checked} проверено · {c.pct}%
                      </span>
                    </div>
                    <Bar s={s} pct={c.pct} color={s.acc} />
                  </div>
                ))}
              </div>
            )}

            {scope !== "rituals" && Object.keys(byClientType).length > 0 && (
              <div className="glass" style={{ padding: "12px 14px", marginTop: 10 }}>
                <div className="card-h">
                  <span className="card-title">По типу клиента</span>
                </div>
                {["🌟 Self", "🤝 Платный", "🎁 Бесплатный"].map((t) => {
                  const b = byClientType[t];
                  if (!b || b.sessions === 0) return null;
                  return (
                    <div key={t} style={{ padding: "6px 0" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                        <span>{t}</span>
                        <span style={{ color: s.tM }}>
                          {b.sessions} {plural(b.sessions, "сессия", "сессии", "сессий")}
                          {b.checked > 0 && ` · ${b.pct}%`}
                        </span>
                      </div>
                      {b.checked > 0 && <Bar s={s} pct={b.pct} color={s.acc} />}
                    </div>
                  );
                })}
              </div>
            )}

            {Object.keys(byPaymentSource).length > 0 && (() => {
              const rows = [
                ["💵 Наличные", byPaymentSource["💵 Наличные"]],
                ["💳 Карта",    byPaymentSource["💳 Карта"]],
                ["🔄 Бартер",   byPaymentSource["🔄 Бартер"]],
                ["🎁 Подарок",  byPaymentSource["🎁 Подарок"]],
              ].filter(([, b]) => b && ((b.sessions || 0) + (b.rituals || 0) > 0));
              if (rows.length === 0) return null;
              return (
                <div className="glass" style={{ padding: "12px 14px", marginTop: 10 }}>
                  <div className="card-h">
                    <span className="card-title">Способы оплаты</span>
                  </div>
                  {rows.map(([label, b]) => {
                    const ns = b.sessions || 0;
                    const nr = b.rituals || 0;
                    const isBarter = label === "🔄 Бартер";
                    const isGift = label === "🎁 Подарок";
                    return (
                      <div key={label} style={{ padding: "6px 0", fontSize: 13 }}>
                        <div style={{ display: "flex", justifyContent: "space-between" }}>
                          <span>{label}</span>
                          <span style={{ color: s.tM }}>
                            {ns > 0 && `${ns} с.`}{ns > 0 && nr > 0 && " · "}{nr > 0 && `${nr} р.`}
                            {!isBarter && !isGift && b.total_rub > 0 &&
                              ` · ${b.total_rub.toLocaleString("ru-RU")}₽`}
                          </span>
                        </div>
                        {isBarter && b.items && b.items.length > 0 && (
                          <div style={{ fontSize: 11, color: s.tM, marginTop: 2, fontStyle: "italic" }}>
                            {b.items.slice(0, 5).join(", ")}
                            {b.items.length > 5 && ` … +${b.items.length - 5}`}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              );
            })()}

            {(avgS != null || avgR != null) && (
              <div className="glass" style={{ padding: "12px 14px", marginTop: 10 }}>
                <div className="card-h">
                  <span className="card-title">⏱ Скорость проверки</span>
                </div>
                {avgS != null && (
                  <div style={{ fontSize: 12, color: s.text, marginTop: 4 }}>
                    Расклады: проверяешь в среднем через {avgS} {avgS === 1 ? "день" : "дн."}
                  </div>
                )}
                {avgR != null && (
                  <div style={{ fontSize: 12, color: s.text, marginTop: 4 }}>
                    Ритуалы: проверяешь в среднем через {avgR} {avgR === 1 ? "день" : "дн."}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </>
  ), document.body);
}
