// Arcana: the work card sheet.
import { useState } from "react";
import { formatShortDate } from "../adapters";
import { apiPost } from "../api";
import { Check, ChevronDown, ChevronRight, Trash2 } from "lucide-react";
import { T, fs } from "../theme.js";
import { normPrio } from "../helpers.js";
import { ActionRow, Chk, Glass } from "../ui/primitives.jsx";
import { Input } from "../ui/forms.jsx";

// ═══════════════════════════════════════════════════════════════
// WORK SHEET — детали + действия (Done / Postpone / Cancel)
// ═══════════════════════════════════════════════════════════════

export function WorkSheet({ s, work, onClose }) {
  const [busy, setBusy] = useState(null);
  const [editOpen, setEditOpen] = useState(false);
  const [newDate, setNewDate] = useState("");
  // Длительность дела (минуты): только заданная пользователем — пинг дедлайна уходит на конец дела.
  const [durOpen, setDurOpen] = useState(false);
  const [dur, setDur] = useState(work.duration_min != null ? String(work.duration_min) : "");
  const [subOverrides, setSubOverrides] = useState({});

  const run = async (label, fn) => {
    setBusy(label);
    try { await fn(); onClose(); }
    catch (e) { alert(`Не получилось: ${e.message}`); }
    finally { setBusy(null); }
  };

  const toggleSub = async (subId, isDone) => {
    if (isDone) return;
    setSubOverrides((o) => ({ ...o, [subId]: true }));
    try {
      const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";
      await fetch(`/api/lists/${subId}/done`, {
        method: "POST",
        headers: { "X-Telegram-Init-Data": initData },
      });
    } catch (_) { /* оптимистично */ }
  };

  const subs = work.subtasks || [];
  const metaCard = (label, value) => (
    <div style={{
      flex: 1, minWidth: 0, padding: "8px 10px",
      background: s.card, border: `1px solid ${s.brd}`,
      borderRadius: 10, backdropFilter: "blur(10px)", textAlign: "center",
    }}>
      <div style={{ fontSize: fs(10), color: s.tM, marginBottom: 2, textTransform: "uppercase", letterSpacing: 0.4 }}>{label}</div>
      <div style={{ fontSize: fs(13), color: s.text, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{value}</div>
    </div>
  );

  const fmtDeadline = (iso) => {
    if (!iso) return "";
    const datePart = formatShortDate(iso);
    const m = String(iso).match(/T(\d{2}):(\d{2})/);
    if (!m) return datePart;
    const hhmm = `${m[1]}:${m[2]}`;
    if (hhmm === "23:59" || hhmm === "00:00") return datePart;
    return `${datePart} ${hhmm}`;
  };
  const deadlineFmt = fmtDeadline(work.deadline);

  return (
    <div>
      <div style={{ ...T.h2, marginBottom: 4 }}>
        {work.title}
      </div>
      {deadlineFmt && (
        <div style={{
          fontSize: fs(12), color: work.is_overdue ? s.red : s.tS,
          fontWeight: work.is_overdue ? 600 : 400, marginBottom: 10,
        }}>
          📅 {deadlineFmt}{work.is_overdue ? " · просрочена" : ""}
        </div>
      )}
      <div style={{ display: "flex", gap: 8, marginBottom: 14 }}>
        {metaCard("Категория", work.category || "—")}
        {metaCard(
          "Дедлайн",
          deadlineFmt
            ? <span style={{ color: work.is_overdue ? s.red : s.text }}>{deadlineFmt}</span>
            : "—"
        )}
        {metaCard("Приоритет", normPrio(work.priority) || "—")}
      </div>
      {work.client?.name && (
        <div style={{ fontSize: fs(12), color: s.tS, marginBottom: 10 }}>👤 {work.client.name}</div>
      )}
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <ActionRow
          s={s}
          icon={<Check size={fs(16)} />}
          label={busy === "done" ? "Сохраняю..." : "Сделано"}
          onClick={() => !busy && run("done", () => apiPost(`/api/arcana/works/${work.id}/done`))}
        />
        <ActionRow
          s={s}
          icon={<Trash2 size={fs(16)} />}
          label={busy === "cancel" ? "Сохраняю..." : "Отменить"}
          onClick={() => !busy && run("cancel", () => apiPost(`/api/arcana/works/${work.id}/cancel`))}
          destructive
        />
      </div>
      <div style={{ marginTop: 6 }}>
        <div
          onClick={() => setEditOpen((v) => !v)}
          style={{
            display: "flex", alignItems: "center", gap: 12, padding: "12px 14px",
            background: s.card, border: `1px solid ${s.brd}`, borderRadius: 12,
            backdropFilter: "blur(10px)", cursor: "pointer", color: s.text,
          }}
        >
          <span style={{ display: "flex" }}>
            {editOpen ? <ChevronDown size={fs(16)} /> : <ChevronRight size={fs(16)} />}
          </span>
          <span style={{ fontSize: fs(14) }}>Перенести</span>
        </div>
        {editOpen && (
          <div style={{ marginTop: 8, padding: "10px 12px", background: s.card, border: `1px solid ${s.brd}`, borderRadius: 12 }}>
            <input
              type="date"
              value={newDate}
              onChange={(e) => setNewDate(e.target.value)}
              style={{
                width: "100%", padding: "10px 12px", borderRadius: 8,
                border: `1px solid ${s.brd}`, background: s.card, color: s.text,
                fontSize: fs(14), marginBottom: 8,
              }}
            />
            <div
              onClick={() => newDate && !busy && run("postpone", () => apiPost(`/api/arcana/works/${work.id}/postpone`, { date: newDate }))}
              style={{
                padding: "10px", textAlign: "center", borderRadius: 10,
                background: newDate ? `${s.acc}28` : s.card,
                border: `1px solid ${newDate ? s.acc : s.brd}`,
                color: newDate ? s.acc : s.tM, fontSize: fs(13), fontWeight: 500,
                cursor: newDate && !busy ? "pointer" : "default",
              }}
            >
              {busy === "postpone" ? "Сохраняю..." : "Сохранить дату"}
            </div>
          </div>
        )}
      </div>
      <div style={{ marginTop: 6 }}>
        <div
          onClick={() => setDurOpen((v) => !v)}
          style={{
            display: "flex", alignItems: "center", gap: 12, padding: "12px 14px",
            background: s.card, border: `1px solid ${s.brd}`, borderRadius: 12,
            backdropFilter: "blur(10px)", cursor: "pointer", color: s.text,
          }}
        >
          <span style={{ display: "flex" }}>
            {durOpen ? <ChevronDown size={fs(16)} /> : <ChevronRight size={fs(16)} />}
          </span>
          <span style={{ fontSize: fs(14) }}>
            ⏱ Длительность{work.duration_min ? ` · ${work.duration_min} мин` : ""}
          </span>
        </div>
        {durOpen && (
          <div style={{ marginTop: 8, padding: "10px 12px", background: s.card, border: `1px solid ${s.brd}`, borderRadius: 12 }}>
            <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 6 }}>
              Минут. Напомню в конце дела; пусто — убрать
            </div>
            <Input s={s} value={dur} onChange={setDur} placeholder="например, 90" type="number" min="1" inputMode="numeric" />
            <div
              onClick={() => !busy && run("duration", () => apiPost(`/api/arcana/works/${work.id}/duration`, { duration_min: dur ? parseInt(dur, 10) : null }))}
              style={{
                marginTop: 8, padding: "10px", textAlign: "center", borderRadius: 10,
                background: `${s.acc}28`, border: `1px solid ${s.acc}`,
                color: s.acc, fontSize: fs(13), fontWeight: 500,
                cursor: busy ? "default" : "pointer",
              }}
            >
              {busy === "duration" ? "Сохраняю..." : "Сохранить длительность"}
            </div>
          </div>
        )}
      </div>
      {subs.length > 0 && (
        <>
          <div style={{ ...T.sub, color: s.text, margin: "16px 0 8px" }}>
            Подзадачи
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {subs.map((sub) => {
              const isDone = subOverrides[sub.id] ?? sub.done;
              return (
                <Glass
                  key={sub.id}
                  s={s}
                  style={{
                    padding: "10px 14px", display: "flex", alignItems: "center", gap: 10,
                    opacity: isDone ? 0.5 : 1, cursor: isDone ? "default" : "pointer",
                  }}
                  onClick={() => toggleSub(sub.id, isDone)}
                >
                  <Chk s={s} done={isDone} />
                  <span style={{
                    flex: 1, fontSize: fs(14), color: s.text,
                    textDecoration: isDone ? "line-through" : "none",
                  }}>{sub.name}</span>
                </Glass>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
