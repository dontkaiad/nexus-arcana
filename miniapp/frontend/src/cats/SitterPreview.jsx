import React, { useState } from "react";
import { apiPost } from "../api";
import { useApi } from "../hooks/useApi";
import { Icon } from "../shell/Brain.jsx";
import { catName } from "../shell/logic.js";
import { fs } from "../theme.js";
import { Empty, ErrorBox } from "../ui/primitives.jsx";

// «Что видит ситтер»: ровно то, что отдаёт GET /api/sitter/lists (тем же кодом), + 🙈 у пунктов инвентаря.
export default function SitterPreview({ s }) {
  const { data, loading, error, refetch } = useApi("/api/lists/sitter-preview");
  const [busyId, setBusyId] = useState(null);
  const [err, setErr] = useState("");
  const hide = async (id) => {
    if (busyId) return;
    setBusyId(id); setErr("");
    try { await apiPost(`/api/lists/${id}/sitter-hidden`, { hidden: true }); refetch(); }
    catch (e) { setErr(e.message || "не получилось"); }
    finally { setBusyId(null); }
  };
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const lists = data?.lists || [];
  const inv = data?.inventory || [];
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(12), color: s.tS }}>
        Покупки и чеклисты — по значку кота, инвентарь виден по умолчанию (скрыть: перечёркнутый глаз).
        Всего: списки {data?.count ?? 0}, инвентарь {data?.inventory_count ?? 0}.
      </div>
      {err && <div style={{ fontSize: fs(12), color: s.red }}>{err}</div>}
      {lists.length === 0 && inv.length === 0 && <Empty s={s} text="Ситтер пока ничего не видит" />}
      {lists.map((l, i) => (
        <div key={`l${i}`}>
          <div className="list-group-h">{l.name || "Список"}</div>
          {l.items.map((x, j) => (
            <div key={j} style={{ fontSize: fs(13), padding: "3px 0" }}>
              {x.done ? "✓ " : ""}{x.name}{x.quantity != null ? ` × ${x.quantity}` : ""}
              {x.note ? <span style={{ color: s.tS }}> — {x.note}</span> : null}
            </div>
          ))}
        </div>
      ))}
      {inv.map((c, i) => (
        <div key={`c${i}`}>
          <div className="list-group-h">{catName(c.category) || "Без категории"}</div>
          {c.items.map((x) => (
            <div key={x.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: fs(13), padding: "3px 0" }}>
              <span style={{ flex: 1, minWidth: 0, wordBreak: "break-word" }}>
                {x.name}{x.quantity != null ? ` × ${x.quantity}` : ""}
                {x.note ? <span style={{ color: s.tS }}> — {x.note}</span> : null}
              </span>
              <span
                onClick={() => hide(x.id)}
                role="button"
                aria-label="Скрыть от ситтера"
                style={{ cursor: busyId ? "not-allowed" : "pointer", opacity: busyId === x.id ? 0.4 : 1, padding: "2px 6px" }}
              ><Icon name="eyeoff" /></span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}
