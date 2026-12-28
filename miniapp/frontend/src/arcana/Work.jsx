// Arcana: what «Работы» keeps beside the week: the finished works and the checklists that belong to none.
import { useUndone } from "../data/undo.js";
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { apiPost } from "../api";
import { T, fs } from "../theme.js";
import { Bar, Empty, ErrorBox, Glass, PrioDot } from "../ui/primitives.jsx";

export function ClosedWorks({ s, openWork }) {
  const { data, loading, error, refetch } = useApi("/api/arcana/works?filter=done");
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const works = data?.works || [];
  if (!works.length) return <Empty s={s} emoji="🗂️" title="Пусто" text="Завершённых работ нет." />;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {works.map((w) => (
        <div key={w.id} className="task glass done" onClick={() => openWork({ id: w.id, payload: w })} style={{ cursor: "pointer" }}>
          <div className="body">
            <div className="title">{w.title}</div>
            <div className="meta">
              <span>{w.status === "archived" ? "в архиве" : "✓ выполнено"}</span>
              {w.client?.name && <span>{w.client.name}</span>}
            </div>
          </div>
          <PrioDot s={s} prio={w.priority} />
        </div>
      ))}
    </div>
  );
}

// #45/C: standalone-чеклисты Арканы (не привязаны к Работе, не бартер).
export function ArChecklists({ s }) {
  const { data, loading, error, refetch } = useApi("/api/arcana/checklists");
  const [open, setOpen] = useState({});
  const [over, setOver] = useState({});
  useUndone(() => setOver({}));

  const toggle = async (id) => {
    setOver((o) => ({ ...o, [id]: true }));
    try { await apiPost(`/api/lists/${id}/done`, {}); } catch (_) { /* оптимистично */ }
  };

  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const lists = data?.checklists || [];
  if (lists.length === 0) {
    return <Empty s={s} emoji="📋" title="Чеклистов нет" text="Отдельные чеклисты появятся здесь. Подзадачи работ — на карточках Работ." />;
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      {lists.map((cl) => {
        const isOpen = open[cl.name] ?? true;
        return (
          <Glass key={cl.name} s={s} style={{ padding: "12px 14px" }}>
            <div
              onClick={() => setOpen((o) => ({ ...o, [cl.name]: !isOpen }))}
              style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}
            >
              <span style={{ ...T.h2, flex: 1, color: s.text }}>
                {cl.name}
              </span>
              <span style={{ fontSize: fs(12), color: s.tS }}>{cl.done}/{cl.total}</span>
              <span style={{ fontSize: fs(12), color: s.tS }}>{isOpen ? "▾" : "▸"}</span>
            </div>
            {cl.total > 0 && (
              <div style={{ marginTop: 6 }}>
                <Bar s={s} pct={cl.total ? (cl.done / cl.total) * 100 : 0} color={s.acc} />
              </div>
            )}
            {isOpen && (
              <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                {cl.items.map((it) => {
                  const done = over[it.id] ?? it.done;
                  return (
                    <div
                      key={it.id}
                      onClick={() => !done && toggle(it.id)}
                      style={{
                        display: "flex", alignItems: "center", gap: 8, fontSize: fs(13),
                        cursor: done ? "default" : "pointer", opacity: done ? 0.5 : 1,
                      }}
                    >
                      <span>{done ? "✅" : "◻️"}</span>
                      <span style={{ textDecoration: done ? "line-through" : "none", color: s.text }}>{it.name}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </Glass>
        );
      })}
    </div>
  );
}
