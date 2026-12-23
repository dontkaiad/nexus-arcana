// Arcana: the ritual screen.
import { useApi } from "../hooks/useApi";
import { adaptRitualDetail } from "../adapters";
import { Clock } from "lucide-react";
import { T, fs } from "../theme.js";
import { fmtDate } from "../helpers.js";
import { Empty, ErrorBox, Glass } from "../ui/primitives.jsx";
import { VerifyButtons } from "./SessionDetail.jsx";

// ═══════════════════════════════════════════════════════════════
// RITUAL DETAIL SHEET
// ═══════════════════════════════════════════════════════════════

export function RitualDetail({ s, id }) {
  const { data, loading, error, refetch } = useApi(id ? `/api/arcana/rituals/${id}` : null, [id]);
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const r = adaptRitualDetail(data);
  if (!r) return null;
  const suppliesTotal = (r.supplies || []).reduce((a, x) => a + (x.price || 0), 0);
  return (
    <div>
      <Glass s={s} style={{ padding: "12px 14px", marginBottom: 12 }}>
        <div style={{ ...T.h1, color: s.text }}>
          {r.name}
        </div>
        <div style={{ fontSize: fs(11), opacity: 0.7, marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
          {[
            r.client ? `👤 ${r.client}` : "👤 личный",
            r.date && `📅 ${r.date}`,
            r.goal && `🎯 ${r.goal}`,
            r.place && `📍 ${r.place}`,
          ].filter(Boolean).map((it, i) => (
            <span key={i}>{it}</span>
          ))}
        </div>
        {/* #8: ритуал в PG всегда «проведён» (плановый живёт в Работах). #10: связь с плановой Работой. */}
        <div style={{ fontSize: fs(11), marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          <span className="pill" style={{ background: s.acc + "22", color: s.acc }}>✅ проведён</span>
          {r.fromWork && (
            <span style={{ color: s.tS }}>🔮 из работы «{r.fromWork.title}»</span>
          )}
        </div>
        {r.question && (
          <div style={{ fontSize: fs(12), color: s.tS, marginTop: 6 }}>
            <span style={{ opacity: 0.7 }}>❓ </span>{r.question}
          </div>
        )}
        {(r.price > 0 || r.barterWhat) && (
          <div style={{
            fontSize: fs(12), marginTop: 6, fontWeight: 500,
            color: (r.debt ?? (r.price - r.paid)) > 0 ? s.red : s.acc,
          }}>
            {/* #8: Источник · Сумма · Долг / бартер — как в 🃏 Раскладах (#7) */}
            {r.barterWhat
              ? `🔄 бартер: ${r.barterWhat}`
              : `💳 ${r.source ? r.source + " · " : ""}${r.price.toLocaleString()} ₽${(r.debt ?? (r.price - r.paid)) > 0 ? ` · долг ${((r.debt ?? (r.price - r.paid))).toLocaleString()} ₽` : " · оплачено"}`}
          </div>
        )}
      </Glass>

      {r.photo_url && (
        <Glass s={s} style={{ padding: 4, marginBottom: 10 }}>
          <img
            src={r.photo_url}
            alt="Фото ритуала"
            style={{ width: "100%", borderRadius: 8, display: "block" }}
          />
        </Glass>
      )}

      {/* #84: расклады-просмотры до/после этого ритуала (sessions.ritual_id) */}
      {r.linkedSessions && r.linkedSessions.length > 0 && (
        <Glass s={s} style={{ padding: "12px 14px", marginBottom: 10 }}>
          <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500, marginBottom: 8 }}>
            🃏 Просмотры ({r.linkedSessions.length})
          </div>
          {r.linkedSessions.map((x, i) => (
            <div key={x.id || i} style={{
              fontSize: fs(12), color: s.tS, marginTop: i ? 4 : 0,
              display: "flex", justifyContent: "space-between", gap: 8,
            }}>
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {x.name}
              </span>
              {x.date && <span style={{ flexShrink: 0, opacity: 0.7 }}>{fmtDate(x.date)}</span>}
            </div>
          ))}
        </Glass>
      )}

      {/* Расходники */}
      <Glass s={s} style={{ padding: "12px 14px", marginBottom: 10 }}>
        <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500, marginBottom: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>🕯️ Расходники</span>
          {/* #8: факт списания из 📦 Инвентаря после ритуала (ritual_writeoff) */}
          {(r.supplies.length > 0 || r.writtenOff) && (
            <span style={{ fontSize: fs(11), fontWeight: 400, color: r.writtenOff ? s.acc : s.tS }}>
              {r.writtenOff ? "📦 списаны из инвентаря" : "📦 не списаны"}
            </span>
          )}
        </div>
        {r.supplies.map((x, i) => (
          <div
            key={i}
            style={{
              display: "flex",
              justifyContent: "space-between",
              padding: "4px 0",
              fontSize: fs(12),
              color: s.text,
            }}
          >
            <span>{x.name} · {x.qty}</span>
            <span style={{ color: s.tS }}>{x.price} ₽</span>
          </div>
        ))}
        <div
          style={{
            borderTop: `1px solid ${s.brd}`,
            marginTop: 6,
            paddingTop: 6,
            display: "flex",
            justifyContent: "space-between",
            fontSize: fs(13),
            fontWeight: 500,
            color: s.acc,
          }}
        >
          <span>Итого</span>
          <span>{suppliesTotal} ₽</span>
        </div>
      </Glass>

      {/* Время */}
      <Glass s={s} style={{ padding: "10px 14px", marginBottom: 10 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <Clock size={fs(14)} color={s.acc} />
          <span style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>Время</span>
          <span style={{ fontSize: fs(13), color: s.tS, marginLeft: "auto" }}>{r.time} мин</span>
        </div>
      </Glass>

      {/* Подношения */}
      {r.offerings && (
        <Glass s={s} style={{ padding: "10px 14px", marginBottom: 10 }}>
          <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500, marginBottom: 4 }}>
            🙏 Подношения / откуп
          </div>
          <div style={{ fontSize: fs(12), color: s.tS }}>{r.offerings}</div>
        </Glass>
      )}

      {/* Силы */}
      {r.powers && (
        <Glass s={s} style={{ padding: "10px 14px", marginBottom: 10 }}>
          <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500, marginBottom: 4 }}>
            ⚡ Силы
          </div>
          <div style={{ fontSize: fs(12), color: s.tS }}>{r.powers}</div>
        </Glass>
      )}

      {/* Структура */}
      <Glass s={s} accent={s.acc} style={{ padding: "10px 14px" }}>
        <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500, marginBottom: 8 }}>
          📕 Структура ритуала
        </div>
        {r.structure.map((step, i) => (
          <div
            key={i}
            style={{
              display: "flex",
              gap: 8,
              padding: "4px 0",
              fontSize: fs(12),
              color: s.text,
            }}
          >
            <span style={{ color: s.tS, minWidth: 16 }}>{i + 1}.</span>
            <span style={{ flex: 1 }}>{step}</span>
          </div>
        ))}
      </Glass>

      <VerifyButtons
        s={s}
        id={r.id}
        path="/api/arcana/rituals"
        action="result"
        onDone={refetch}
        options={[
          { label: "✓ Сработал", status: "✅ Сработало", c: "#22c55e" },
          { label: "~ Частично", status: "〰️ Частично", c: "#f59e0b" },
          { label: "✗ Нет", status: "❌ Не сработало", c: "#ef4444" },
        ]}
      />
    </div>
  );
}
