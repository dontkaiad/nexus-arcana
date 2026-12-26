// Nexus: the task card sheet.
import { Icon } from '../shell/Brain.jsx'
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptLists, formatShortDate } from "../adapters";
import { apiPost } from "../api";
import ErrorBoundary from "../components/ErrorBoundary.jsx";
import { Bell, Check, ChevronDown, ChevronRight, RotateCcw, Trash2 } from "lucide-react";
import { T, fs } from "../theme.js";
import { ActionRow, Chk, Glass } from "../ui/primitives.jsx";
import { DoneSection, TaskChecklistRow } from "./Lists.jsx";
import { TaskEditForm } from "./forms.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// TASK SHEET (с working write actions)
// ═══════════════════════════════════════════════════════════════

export function TaskSheet({ s, task, onClose, onClosed, hideChecklist }) {
  const [busy, setBusy] = useState(null);
  const [editOpen, setEditOpen] = useState(false);
  const run = async (label, fn) => {
    setBusy(label);
    try {
      await fn();
      if ((label === "done" || label === "cancel") && task.id) onClosed?.(task.id);
      onClose();
    } catch (e) {
      if (!e.declined) notify(e.said || `Не получилось: ${e.message}`);
    } finally {
      setBusy(null);
    }
  };
  // wave8.46: чеклист задачи — items из /api/lists?type=check&group=<title>
  const checklistPath = task.title && !hideChecklist
    ? `/api/lists?type=check&group=${encodeURIComponent(task.title)}`
    : null;
  const { data: clData, refetch: clRefetch } = useApi(checklistPath, [task.title]);
  const checklist = clData ? adaptLists(clData) : [];
  // hook order должен быть стабильным — clOverrides объявляем ДО early return для closed-ветки.
  const [clOverrides, setClOverrides] = useState({});
  const [showDoneCl, setShowDoneCl] = useState(false);
  // wave8.62: закрытые задачи (done/cancelled) — read-only вид + кнопка «Восстановить» + read-only чеклист.
  const isClosed = task.status === "done" || task.status === "cancelled";
  if (isClosed) {
    const metaCard = (label, value) => (
      <div
        style={{
          flex: 1, minWidth: 0, padding: "8px 10px",
          background: s.card, border: `1px solid ${s.brd}`,
          borderRadius: 10, textAlign: "center",
        }}
      >
        <div style={{ fontSize: fs(10), color: s.tM, marginBottom: 2, textTransform: "uppercase", letterSpacing: 0.4 }}>
          {label}
        </div>
        <div style={{ fontSize: fs(13), color: s.text, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          {value}
        </div>
      </div>
    );
    const closedLabel = task.status === "done" ? "закрыто" : "отменено";
    const closedDate = task.closedAt ? formatShortDate(task.closedAt) : null;
    return (
      <div>
        <div style={{ display: "flex", gap: 8, marginBottom: 14 }}>
          {metaCard("Категория", task.cat || "—")}
          {metaCard("Дедлайн", task.date || task.time || task.rpt || "—")}
          {metaCard("Приоритет", task.prio || "—")}
        </div>
        {closedDate && (
          <div style={{ fontSize: fs(12), color: s.tM, marginBottom: 12, textAlign: "center" }}>
            {closedLabel} {closedDate}
          </div>
        )}
        {task.note && (
          <div style={{ fontSize: fs(12), color: s.tM, marginBottom: 12, display: "flex", alignItems: "flex-start", gap: 6 }}>
            <Icon name="note" />
            <span style={{ wordBreak: "break-word" }}>{task.note}</span>
          </div>
        )}
        <ActionRow
          s={s}
          icon={<RotateCcw size={fs(16)} />}
          label={busy === "reopen" ? "Сохраняю..." : "↩️ Восстановить"}
          onClick={() => !busy && task.id && run("reopen", () => apiPost(`/api/tasks/${task.id}/reopen`))}
        />
        {checklist.length > 0 && (
          <>
            <div style={{ ...T.sub, color: s.text, margin: "16px 0 8px" }}>
              Чеклист
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              {checklist.map((it) => (
                <Glass
                  key={it.id}
                  s={s}
                  style={{
                    padding: "10px 14px",
                    display: "flex", alignItems: "center", gap: 10,
                    opacity: it.done ? 0.5 : 0.7, cursor: "default",
                  }}
                >
                  <Chk s={s} done={it.done} />
                  <span style={{
                    flex: 1, fontSize: fs(15), color: s.text,
                    textDecoration: it.done ? "line-through" : "none",
                    wordBreak: "break-word",
                  }}>
                    {it.name}
                  </span>
                </Glass>
              ))}
            </div>
          </>
        )}
      </div>
    );
  }
  const clItems = checklist.map((x) =>
    x.id in clOverrides ? { ...x, done: clOverrides[x.id] } : x,
  );
  const toggleCl = async (item) => {
    if (item.done) return;
    setClOverrides((p) => ({ ...p, [item.id]: true }));
    try {
      await apiPost(`/api/lists/${item.id}/done`);
      setTimeout(clRefetch, 500);
    } catch (e) {
      setClOverrides((p) => { const n = { ...p }; delete n[item.id]; return n; });
      notify("Не удалось отметить");
    }
  };
  const metaCard = (label, value) => (
    <div
      style={{
        flex: 1,
        minWidth: 0,
        padding: "8px 10px",
        background: s.card,
        border: `1px solid ${s.brd}`,
        borderRadius: 10,
        textAlign: "center",
      }}
    >
      <div style={{ fontSize: fs(10), color: s.tM, marginBottom: 2, textTransform: "uppercase", letterSpacing: 0.4 }}>
        {label}
      </div>
      <div style={{ fontSize: fs(13), color: s.text, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
        {value}
      </div>
    </div>
  );
  return (
    <div>
      <div style={{ display: "flex", gap: 8, marginBottom: 14 }}>
        {metaCard("Категория", task.cat || "—")}
        {metaCard("Дедлайн", task.date || task.time || task.rpt || "—")}
        {metaCard("Приоритет", task.prio || "—")}
      </div>
      {(task.reminderTime || task.reminderDate) && (
        <div style={{ fontSize: fs(12), color: s.tM, marginBottom: 12, display: "flex", alignItems: "center", gap: 6 }}>
          <Bell size={fs(13)} />
          <span>{[task.reminderDate, task.reminderTime].filter(Boolean).join(" ")}</span>
        </div>
      )}
      {task.note && (
        <div style={{ fontSize: fs(12), color: s.tM, marginBottom: 12, display: "flex", alignItems: "flex-start", gap: 6 }}>
          <Icon name="note" />
          <span style={{ wordBreak: "break-word" }}>{task.note}</span>
        </div>
      )}
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <ActionRow
          s={s}
          icon={<Check size={fs(16)} />}
          label={busy === "done" ? "Сохраняю..." : "Сделано"}
          onClick={() => !busy && task.id && run("done", () => apiPost(`/api/tasks/${task.id}/done`))}
        />
        <ActionRow
          s={s}
          icon={<Trash2 size={fs(16)} />}
          label={busy === "cancel" ? "Сохраняю..." : "Отменить"}
          onClick={() => !busy && task.id && run("cancel", () => apiPost(`/api/tasks/${task.id}/cancel`))}
          destructive
        />
      </div>
      {/* wave8.61: форма «Перенести» скрыта под дизклоужером в стиле
          ActionRow (как «Сделано»/«Отменить»), чтобы не было дубля
          категории/приоритета под мета-шапкой. */}
      <div style={{ marginTop: 6 }}>
        <div
          onClick={() => setEditOpen((v) => !v)}
          style={{
            display: "flex",
            alignItems: "center",
            gap: 12,
            padding: "12px 14px",
            background: s.card,
            border: `1px solid ${s.brd}`,
            borderRadius: 12,
            cursor: "pointer",
            color: s.text,
          }}
        >
          <span style={{ display: "flex" }}>
            {editOpen
              ? <ChevronDown size={fs(16)} />
              : <ChevronRight size={fs(16)} />}
          </span>
          <span style={{ fontSize: fs(14) }}>Редактировать</span>
        </div>
        {editOpen && (
          <div style={{ marginTop: 8 }}>
            <ErrorBoundary label="task-edit" inline onBack={() => setEditOpen(false)}>
              <TaskEditForm
                s={s}
                task={task}
                busy={busy === "edit"}
                onSave={(payload) => run("edit", () => apiPost(`/api/tasks/${task.id}/edit`, payload))}
              />
            </ErrorBoundary>
          </div>
        )}
      </div>
      {clItems.length > 0 && (() => {
        const activeCl = clItems.filter((it) => !it.done);
        const doneCl = clItems.filter((it) => it.done);
        return (
        <>
          <div style={{ ...T.sub, color: s.text, margin: "16px 0 8px" }}>
            Чеклист
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {activeCl.map((it) => (
              <TaskChecklistRow key={it.id} s={s} item={it} onToggle={toggleCl} />
            ))}
          </div>
          {doneCl.length > 0 && (
            <DoneSection s={s} label="Выполнено" count={doneCl.length}
              open={showDoneCl} onToggle={() => setShowDoneCl(!showDoneCl)}>
              <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                {doneCl.map((it) => (
                  <TaskChecklistRow key={it.id} s={s} item={it} onToggle={toggleCl} />
                ))}
              </div>
            </DoneSection>
          )}
        </>
        );
      })()}
    </div>
  );
}
