// The quick-add form dispatcher (both bots).
import { useRef, useState } from "react";
import { useOnce } from "../once.js";
import { fs } from "../theme.js";
import { SubmitBtn } from "../ui/forms.jsx";
import { ExpenseForm, ListAddForm, NoteForm, TaskForm } from "../nexus/forms.jsx";
import { ClientForm, GrimoireForm, SessionPhotoUpload, WorkForm } from "../arcana/forms.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// QUICK FORMS (FAB → выбранная категория → форма)
// ═══════════════════════════════════════════════════════════════

export const FAB_TITLE = {
  expense: "Финансы",
  task: "Новая задача",
  note: "Новая заметка",
  list: "В список",
  memory: "В память",
  photo: "Фото расклада",
  ritual_photo: "Фото ритуала",
  voice: "Голосом",
  client: "Новый клиент",
  session: "Новый расклад",
  ritual: "Новый ритуал",
  work: "Новая работа",
  grimoire: "В гримуар",  // #203: форма создания записи гримуара
};

export function QuickForm({ s, kind, onDone, botType = "nexus" }) {
  const [busy, setBusy] = useState(false);
  const idemKeyRef = useRef(crypto.randomUUID());
  const once = useOnce((run) => run());
  const wrap = (fn) => () => once(async () => {
    setBusy(true);
    const idemKey = idemKeyRef.current;
    try {
      await fn(idemKey);
      idemKeyRef.current = crypto.randomUUID();
      onDone();
    } catch (e) {
      // #189: нет сети → запись легла в офлайн-очередь, это не ошибка
      if (e && e.keepOpen) {
        idemKeyRef.current = crypto.randomUUID();     // форма ждёт ответа пользователя (кто это / создать карточку)
      } else if (e && e.queued) {
        idemKeyRef.current = crypto.randomUUID();
        onDone();
      } else {
        notify(`Не получилось: ${e.message}`);
      }
    } finally {
      setBusy(false);
    }
  });

  if (kind === "expense") return <ExpenseForm s={s} onSubmit={wrap} busy={busy} botType={botType} />;
  if (kind === "task") return <TaskForm s={s} onSubmit={wrap} busy={busy} />;
  if (kind === "note" || kind === "memory") return <NoteForm s={s} onSubmit={wrap} busy={busy} onDone={onDone} />;
  if (kind === "list") return <ListAddForm s={s} onSubmit={wrap} busy={busy} />;
  if (kind === "client") return <ClientForm s={s} onSubmit={wrap} busy={busy} />;
  if (kind === "work") return <WorkForm s={s} onSubmit={wrap} busy={busy} />;
  if (kind === "grimoire") return <GrimoireForm s={s} onSubmit={wrap} busy={busy} />;
  if (kind === "photo") return <SessionPhotoUpload s={s} onDone={onDone} />;
  if (kind === "ritual_photo") return <SessionPhotoUpload s={s} onDone={onDone} mode="ritual" />;

  return (
    <div style={{ padding: "12px 4px" }}>
      <div style={{ fontSize: fs(13), color: s.text, marginBottom: 8 }}>
        Coming soon: добавление через бота.
      </div>
      <SubmitBtn s={s} onClick={onDone} label="Закрыть" />
    </div>
  );
}
