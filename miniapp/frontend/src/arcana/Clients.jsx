// Arcana: clients tab.
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptClients } from "../adapters";
import { SelfListCard } from "../components/self/SelfClientCard.jsx";
import { fs } from "../theme.js";
import { plural } from "../helpers.js";
import { Empty, ErrorBox, Glass, Metric } from "../ui/primitives.jsx";
import { CashSheet } from "./CashStats.jsx";
import { DebtsSheet } from "./Debts.jsx";
import { ClientAvatar } from "./Grimoire.jsx";

// ═══════════════════════════════════════════════════════════════
// ARCANA — CLIENTS
// ═══════════════════════════════════════════════════════════════

export function ArClients({ s, openClient }) {
  const { data, loading, error, refetch } = useApi("/api/arcana/clients");
  const barterApi = useApi("/api/arcana/barter?only_open=true");
  const pnlApi = useApi("/api/arcana/finance/pnl");
  const debtsApi = useApi("/api/arcana/debts");
  const [cashSheet, setCashSheet] = useState(false);
  const [debtsSheet, setDebtsSheet] = useState(false);
  const view = loading || error
    ? { clients: [], total: 0, total_debt: 0, total_paid_all: 0 }
    : adaptClients(data);
  const total = view.total || view.clients.length;
  const debt = view.total_debt;
  const earned = view.total_paid_all || 0;
  const barterOpen = barterApi.data?.open_count || 0;
  const fmtK = (v) => v >= 1000 ? `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)}к` : `${v}`;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Glass s={s}>
        <span className="page-title">Клиенты</span>
        <div style={{ display: "flex", gap: 6, marginTop: 10 }}>
          <Metric s={s} v={total} sub="всего" />
          <div style={{ flex: 1, cursor: "pointer" }} onClick={() => setCashSheet(true)}>
            <Metric
              s={s}
              v={earned > 0 ? fmtK(earned) : "0"}
              unit="₽"
              sub="заработано"
              accent={earned > 0 ? s.acc : undefined}
            />
          </div>
          <div style={{ flex: 1, cursor: "pointer" }} onClick={() => setDebtsSheet(true)}>
            <Metric
              s={s}
              v={debt > 0 ? fmtK(debt) : "0"}
              unit="₽"
              sub="долги"
              accent={debt > 0 ? s.red : undefined}
            />
          </div>
        </div>
        {barterOpen > 0 && (
          <div style={{ fontSize: fs(11), color: s.tS, marginTop: 6 }}>
            🔄 Бартер: {barterOpen} {plural(barterOpen, "открытый", "открытых", "открытых")}
          </div>
        )}
      </Glass>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {[barterApi, pnlApi, debtsApi].filter((x) => x.error).slice(0, 1).map((x) => <ErrorBox key="side" s={s} error={x.error}
        refetch={() => { barterApi.refetch(); pnlApi.refetch(); debtsApi.refetch(); }} />)}
      {!loading && !error && view.clients.length === 0 && (
        <Empty s={s} emoji="👥" title="Пока без клиентов" text="Когда придёт первый — появится здесь." />
      )}
      {!loading && !error && view.clients.map((c) => (
        c.self ? (
          <SelfListCard key={c.id} client={c} onClick={() => openClient({ id: c.id })} />
        ) : (
        <Glass
          key={c.id}
          s={s}
          style={{ padding: "10px 14px", marginBottom: 4 }}
          onClick={() => openClient({ id: c.id })}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
              <ClientAvatar s={s} photoUrl={c.photoUrl} initial={c.initial} size={36} />
              <div>
                <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>
                  {c.type && <span title={c.type_full}>{c.type} </span>}
                  {c.name}
                  {c.self && (
                    <span style={{ color: s.tS, fontWeight: 400, fontSize: fs(11) }}> · я</span>
                  )}
                </div>
                <div style={{ fontSize: fs(10), color: s.tM }}>
                  {c.sessions} сеансов · {c.rituals} ритуалов
                  {c.barter_count > 0 && (
                    <> · <span style={{ color: s.acc }}>🔄 {c.barter_count} {c.barter_count === 1 ? "бартер" : "бартера"}</span></>
                  )}
                </div>
              </div>
            </div>
            {c.debt > 0 && (
              <span style={{ fontSize: fs(13), color: s.red, fontWeight: 500 }}>
                {c.debt.toLocaleString()} ₽
              </span>
            )}
          </div>
        </Glass>
        )
      ))}
      {cashSheet && pnlApi.data && (
        <CashSheet
          s={s}
          pnl={pnlApi.data}
          onClose={() => setCashSheet(false)}
          onPaid={() => { setCashSheet(false); pnlApi.refetch?.(); refetch?.(); }}
        />
      )}
      {debtsSheet && (
        <DebtsSheet
          s={s}
          data={debtsApi.data}
          onClose={() => setDebtsSheet(false)}
        />
      )}
    </div>
  );
}
