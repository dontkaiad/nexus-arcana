// Arcana: debts sheet.
import { useState } from "react";
import { createPortal } from "react-dom";
import { H, T, fs } from "../theme.js";
import { Glass } from "../ui/primitives.jsx";

// ═══════════════════════════════════════════════════════════════
// ARCANA — DEBTS SHEET
// ═══════════════════════════════════════════════════════════════

export function DebtsSheet({ s, data, onClose }) {
  const [openMoney, setOpenMoney] = useState({});
  const [openBarter, setOpenBarter] = useState({});
  const money = data?.money || [];
  const barter = data?.barter || [];
  const totals = data?.totals || { money: 0, barter_items: 0 };
  const allEmpty = money.length === 0 && barter.length === 0;

  return createPortal((
    <>
      <div className="acc-sheet-overlay" onClick={onClose} />
      <div className="acc-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="acc-grip" />
        <div className="card-h">
          <span className="card-title" style={{ fontSize: 22 }}>
            Долги · {totals.money.toLocaleString()}₽ · {totals.barter_items} бартер
          </span>
        </div>

        {allEmpty && (
          <div style={{ textAlign: "center", padding: "40px 0", fontSize: fs(15), color: s.tS }}>
            Все чисты ✨
          </div>
        )}

        {!allEmpty && (
          <>
            <div style={{ ...T.sub, marginTop: 12, marginBottom: 6 }}>💸 Деньги</div>
            {money.length === 0 && (
              <div style={{ fontSize: fs(12), color: s.tS, marginBottom: 10 }}>Никто не должен ✨</div>
            )}
            {money.map((b) => {
              const opened = !!openMoney[b.client_id];
              return (
                <Glass
                  key={b.client_id || "_orphan"}
                  s={s}
                  style={{ padding: "10px 12px", marginBottom: 6, cursor: "pointer" }}
                  onClick={() => setOpenMoney((o) => ({ ...o, [b.client_id]: !opened }))}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <div style={{ fontSize: fs(13), fontWeight: 500 }}>
                      {b.client_type && <span>{b.client_type} </span>}{b.client_name}
                    </div>
                    <div style={{ fontSize: fs(14), fontFamily: H, color: s.amber, fontWeight: 500 }}>
                      {b.amount.toLocaleString()}₽
                    </div>
                  </div>
                  {opened && (
                    <div style={{ marginTop: 8, fontSize: fs(12), color: s.tS, lineHeight: 1.6 }}>
                      {b.items.map((it) => (
                        <div key={it.id}>
                          {it.kind === "ritual" ? "🕯" : "🃏"} {it.desc} ·{" "}
                          <span style={{ color: s.text }}>{it.paid.toLocaleString()}/{it.amount.toLocaleString()}₽</span>
                        </div>
                      ))}
                    </div>
                  )}
                </Glass>
              );
            })}

            <div style={{ ...T.sub, marginTop: 16, marginBottom: 6 }}>🔄 Бартер</div>
            {barter.length === 0 && (
              <div style={{ fontSize: fs(12), color: s.tS, marginBottom: 10 }}>Все бартеры закрыты ✨</div>
            )}
            {barter.map((b) => {
              const key = b.client_id || "_orphan";
              const opened = !!openBarter[key];
              const isOrphan = !b.client_id;
              return (
                <Glass
                  key={key}
                  s={s}
                  style={{ padding: "10px 12px", marginBottom: 6, cursor: "pointer" }}
                  onClick={() => setOpenBarter((o) => ({ ...o, [key]: !opened }))}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <div style={{ fontSize: fs(13), fontWeight: 500 }}>
                      {b.client_type && <span>{b.client_type} </span>}{b.client_name}
                      {isOrphan && (
                        <span style={{ color: s.tS, fontWeight: 400, fontSize: fs(11) }}> · без привязки</span>
                      )}
                    </div>
                    <div style={{ fontSize: fs(13), color: s.acc, fontWeight: 500 }}>
                      {b.items.length}
                    </div>
                  </div>
                  {opened && (
                    <div style={{ marginTop: 8, fontSize: fs(12), color: s.tS, lineHeight: 1.6 }}>
                      {b.items.map((it) => (
                        <div key={it.id}>
                          • {it.name}{it.group && <span style={{ opacity: 0.7 }}> · {it.group}</span>}
                        </div>
                      ))}
                    </div>
                  )}
                </Glass>
              );
            })}
          </>
        )}
      </div>
    </>
  ), document.body);
}
