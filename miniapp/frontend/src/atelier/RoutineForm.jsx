import React, { useState } from "react";
import { api } from "./api.js";
import { SCHEDULES, formFromRoutine, routinePayload } from "./logic.js";
import Select, { choices } from "./Select.jsx";
import { ConfirmButton, ErrorNote, Field, Icon, Modal } from "./ui.jsx";

/** One step: what to do and, if it uses one, which of her things; it moves up, down or out. */
function StepRow({ step, index, count, things, onChange, onMove, onRemove }) {
  return (
    <li className="entry-edit">
      <span className="grow min0">
        <input aria-label={`Шаг ${index + 1}`} value={step.text} maxLength={300} placeholder="что сделать"
          onChange={(e) => onChange({ ...step, text: e.target.value })} />
        <Select label={`Средство для шага ${index + 1}`} quietLabel value={step.item_id ? String(step.item_id) : ""} placeholder="без средства"
          options={[{ value: "", label: "без средства" }, ...things]}
          onChange={(id) => onChange({ ...step, item_id: id ? Number(id) : null })} />
      </span>
      <button type="button" className="icon-btn flip" aria-label="Выше" disabled={index === 0} onClick={() => onMove(-1)}>
        <Icon name="down" size={16} />
      </button>
      <button type="button" className="icon-btn" aria-label="Ниже" disabled={index === count - 1} onClick={() => onMove(1)}>
        <Icon name="down" size={16} />
      </button>
      <button type="button" className="icon-btn" aria-label="Убрать шаг" onClick={onRemove}><Icon name="close" size={16} /></button>
    </li>
  );
}

/** Make (routine = null) or change a routine: its name, when it is done and its steps. */
export default function RoutineForm({ routine, items, onClose, onSaved }) {
  const isNew = !routine;
  const [form, setForm] = useState(() => formFromRoutine(routine));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const things = items.filter((i) => i.state === "owned" || i.state === "wishlist")
    .map((i) => ({ value: String(i.id), label: i.state === "wishlist" ? `${i.name} · вишлист` : i.name }));
  const steps = (change) => setForm((f) => ({ ...f, steps: change(f.steps) }));
  const move = (index, step) => steps((list) => {
    const next = [...list];
    [next[index], next[index + step]] = [next[index + step], next[index]];
    return next;
  });

  async function send(call) {
    setBusy(true);
    setError("");
    try { await call(); await onSaved(); } catch (err) { setError(err.message); setBusy(false); }
  }
  function submit(e) {
    e.preventDefault();
    const { body, error: problem } = routinePayload(form);
    if (problem) return setError(problem);
    return send(() => api(isNew ? "/routines" : `/routines/${routine.id}`, { method: isNew ? "POST" : "PATCH", body }));
  }

  const footer = (
    <div className="row">
      <button type="submit" form="routine-form" className="btn btn-fill grow" disabled={busy}>{isNew ? "Добавить" : "Сохранить"}</button>
      <button type="button" className="btn btn-line" onClick={onClose}>Отмена</button>
    </div>
  );
  return (
    <Modal title={isNew ? "Новая рутина" : "Правка рутины"} onClose={onClose} footer={footer} dismissable={false}>
      <form id="routine-form" className="form-grid" onSubmit={submit} noValidate>
        <ErrorNote>{error}</ErrorNote>
        <Field label="Название" wide><input value={form.name} onChange={set("name")} maxLength={200} required autoFocus={isNew} /></Field>
        <Select label="Как часто" value={form.schedule_kind} onChange={(value) => setForm((f) => ({ ...f, schedule_kind: value }))}
          placeholder="без расписания" options={choices(SCHEDULES, "без расписания")} />
        {form.schedule_kind === "every_n_days"
          ? <Field label="Через сколько дней"><input inputMode="numeric" value={form.every_n_days} onChange={set("every_n_days")} /></Field> : null}
        <Field label="Периодичность словами" hint="например: по воскресеньям"><input value={form.periodicity} onChange={set("periodicity")} maxLength={120} /></Field>
        <Field label="Когда делать" hint="условие: после бассейна, перед выходом" wide><input value={form.condition} onChange={set("condition")} maxLength={500} /></Field>
        <div className="field field-wide">
          <span className="label">Шаги</span>
          {form.steps.length ? (
            <ol className="entries">
              {form.steps.map((step, index) => (
                // eslint-disable-next-line react/no-array-index-key -- steps have no id of their own and may repeat
                <StepRow key={index} step={step} index={index} count={form.steps.length} things={things}
                  onChange={(next) => steps((list) => list.map((s, i) => (i === index ? next : s)))}
                  onMove={(dir) => move(index, dir)} onRemove={() => steps((list) => list.filter((_, i) => i !== index))} />
              ))}
            </ol>
          ) : <p className="muted">Пока пусто.</p>}
          <div className="row">
            <button type="button" className="btn btn-quiet" onClick={() => steps((list) => [...list, { text: "", item_id: null }])}>
              <Icon name="plus" size={16} /> шаг
            </button>
          </div>
        </div>
        <Field label="Заметки" wide><textarea rows={3} value={form.notes} onChange={set("notes")} maxLength={4000} /></Field>
        {isNew ? null : (
          <div className="field field-wide">
            <ConfirmButton className="btn btn-danger" confirm="Удалить рутину? Средства останутся"
              onConfirm={() => send(() => api(`/routines/${routine.id}`, { method: "DELETE" }))}>
              Удалить рутину
            </ConfirmButton>
          </div>
        )}
      </form>
    </Modal>
  );
}
