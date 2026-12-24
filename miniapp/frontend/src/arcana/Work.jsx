// Arcana: works tab and checklists.
import { useUndone } from "../data/undo.js";
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { apiPost } from "../api";
import { T, fs } from "../theme.js";
import { Bar, Empty, ErrorBox, Glass, Pill, PrioDot } from "../ui/primitives.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// ARCANA — WORK (работы)
// ═══════════════════════════════════════════════════════════════

const AR_WORK_TABS = [
  ["active", "Активные"], ["overdue", "Просрочено"],
  ["done", "Завершено"], ["all", "Все"],
];

export function ArWork({ s, openWork }) {
  const [view, setView] = useState("works");  // works | checklists (#45/C)
  const [f, setF] = useState("active");  // #153: паритет с задачами Nexus
  const { data, loading, error, refetch } = useApi(
    view === "works" ? `/api/arcana/works?filter=${f}` : null, [f, view]
  );
  const [expanded, setExpanded] = useState({});
  const [subOverrides, setSubOverrides] = useState({});
  useUndone(() => setSubOverrides({}));

  const works = data?.works || [];
  const counts = data?.counts || {};
  const isDone = f === "done";

  const toggleExpand = (id) => setExpanded((e) => ({ ...e, [id]: !e[id] }));
  const toggleSub = async (subId) => {
    setSubOverrides((o) => ({ ...o, [subId]: !o[subId] }));
    try { await apiPost(`/api/lists/${subId}/done`); }
    catch (e) { if (!e.queued) { setSubOverrides((o) => ({ ...o, [subId]: !o[subId] })); notify("Не получилось отметить"); } }
  };

  if (view === "checklists") {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <div className="page-title" style={{ marginBottom: 10 }}>Работы</div>
        <div className="tabrow" style={{ display: "flex", gap: 6, marginBottom: 10 }}>
          <Pill s={s} active={false} onClick={() => setView("works")}>🔮 Работы</Pill>
          <Pill s={s} active onClick={() => setView("checklists")}>📋 Чеклисты</Pill>
        </div>
        <ArChecklists s={s} />
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="page-title" style={{ marginBottom: 10 }}>Работы</div>
      <div className="tabrow" style={{ display: "flex", gap: 6, marginBottom: 10 }}>
        <Pill s={s} active onClick={() => setView("works")}>🔮 Работы</Pill>
        <Pill s={s} active={false} onClick={() => setView("checklists")}>📋 Чеклисты</Pill>
      </div>
      <div className="pills tabrow" style={{ marginBottom: 10 }}>
        {AR_WORK_TABS.map(([k, l]) => (
          <Pill key={k} s={s} active={f === k} onClick={() => setF(k)}>
            {l}{k === "overdue" && counts.overdue > 0 ? ` ${counts.overdue}` : ""}
          </Pill>
        ))}
      </div>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && works.length === 0 && (
        f === "overdue"
          ? <Empty s={s} emoji="🌿" title="Чисто" text="Просроченных работ нет." />
          : f === "done"
            ? <Empty s={s} emoji="🗂️" title="Пусто" text="Завершённых работ нет." />
            : <Empty s={s} emoji="🌙" title="Работ нет" text="Передохни." />
      )}
      {works.map((w) => {
        const subs = w.subtasks || [];
        const open = expanded[w.id];
        const total = subs.length;
        const done = subs.filter((x) => (subOverrides[x.id] ?? x.done)).length;
        return (
          <div
            key={w.id}
            className="task glass"
            style={{
              flexDirection: "column", alignItems: "stretch",
              cursor: openWork ? "pointer" : "default",
              opacity: isDone ? 0.6 : 1,
            }}
            onClick={openWork ? () => openWork({ id: w.id, payload: w }) : undefined}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <div className="body" style={{ flex: 1 }}>
                <div className="title" style={{ textDecoration: isDone ? "line-through" : "none" }}>{w.title}</div>
                <div className="meta">
                  {isDone && <span>{w.status === "archived" ? "🗄️ архив" : "✅ выполнено"}</span>}
                  {!isDone && w.is_overdue && (
                    <span style={{ color: s.red, fontWeight: 600 }}>просрочена</span>
                  )}
                  {!isDone && w.deadline_label && !w.is_overdue && (
                    <span>{w.deadline_label}</span>
                  )}
                  {/* #8: расклад/ритуал в Работах = запланированная практика.
                      Станет 🃏 Раскладом / 🕯 Ритуалом → Работа закроется. */}
                  {!isDone && /(Расклад|Ритуал)/i.test(w.category || "") && (
                    <span style={{ color: s.acc }}> · 🔵 запланирован</span>
                  )}
                  {/* #10: напоминание — паритет с Nexus задачами */}
                  {(w.reminder_time || w.reminder) && (
                    <span> · 🔔 {w.reminder_time || (w.reminder || "").slice(0, 16).replace("T", " ")}{w.reminder_time && w.reminder_time_origin ? ` (${w.reminder_time_origin})` : ""}</span>
                  )}
                  {w.client?.name && <span> · 👤 {w.client.name}</span>}
                  {total > 0 && (
                    <span
                      onClick={(e) => { e.stopPropagation(); toggleExpand(w.id); }}
                      style={{ cursor: "pointer", marginLeft: 8 }}
                    >
                      📋 {done}/{total} {open ? "▾" : "▸"}
                    </span>
                  )}
                </div>
              </div>
              {w.category && <div className="cat-badge">{String(w.category).split(" ")[0]}</div>}
              <PrioDot s={s} prio={w.priority} />
            </div>
            {open && total > 0 && (
              <div style={{ marginTop: 8, paddingLeft: 6, display: "flex", flexDirection: "column", gap: 4 }}>
                {subs.map((sub) => {
                  const isDone = subOverrides[sub.id] ?? sub.done;
                  return (
                    <div
                      key={sub.id}
                      onClick={(e) => { e.stopPropagation(); if (!isDone) toggleSub(sub.id); }}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        cursor: isDone ? "default" : "pointer",
                        opacity: isDone ? 0.55 : 1,
                        fontSize: fs(12),
                      }}
                    >
                      <span>{isDone ? "✅" : "◻️"}</span>
                      <span style={{ textDecoration: isDone ? "line-through" : "none" }}>
                        {sub.name}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// #45/C: standalone-чеклисты Арканы (не привязаны к Работе, не бартер).
function ArChecklists({ s }) {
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
