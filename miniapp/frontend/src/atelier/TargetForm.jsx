import React, { useState } from "react";
import { api } from "./api.js";
import { TYPES, formFromTarget, targetLabel, targetPayload } from "./logic.js";
import Select, { choices } from "./Select.jsx";
import { ConfirmButton, ErrorNote, Field, Modal } from "./ui.jsx";

/** Create (target = null) or edit a point of the wardrobe plan. Removing it keeps the things themselves. */
export default function TargetForm({ target, type, onClose, onSaved }) {
  const isNew = !target;
  const [form, setForm] = useState(() => formFromTarget(target, type));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  async function send(call) {
    setBusy(true);
    setError("");
    try { await call(); await onSaved(); } catch (err) { setError(err.message); setBusy(false); }
  }
  function submit(e) {
    e.preventDefault();
    const { body, error: problem } = targetPayload(form, target);
    if (problem) return setError(problem);
    return send(() => api(isNew ? "/targets" : `/targets/${target.id}`, { method: isNew ? "POST" : "PATCH", body }));
  }

  const footer = (
    <div className="row">
      <button type="submit" form="target-form" className="btn btn-fill grow" disabled={busy}>{isNew ? "Добавить" : "Сохранить"}</button>
      <button type="button" className="btn btn-line" onClick={onClose}>Отмена</button>
    </div>
  );
  return (
    <Modal title={isNew ? "Новый пункт плана" : "Правка пункта"} onClose={onClose} footer={footer} dismissable={false}>
      <form id="target-form" className="form-grid" onSubmit={submit} noValidate>
        <ErrorNote>{error}</ErrorNote>
        <Field label="Название" hint="например: боди, серьги, шампунь" wide>
          <input value={form.category} onChange={set("category")} maxLength={80} required autoFocus={isNew} />
        </Field>
        <Field label="Сколько нужно"><input inputMode="numeric" value={form.target_qty} onChange={set("target_qty")} /></Field>
        <Select label="Раздел" value={form.type} onChange={(value) => setForm((f) => ({ ...f, type: value }))}
          placeholder="без раздела" options={choices(TYPES, "без раздела")} />
        <Field label="Что именно" wide><textarea rows={2} value={form.spec} onChange={set("spec")} maxLength={500} /></Field>
        <Field label="Заметка" wide><textarea rows={2} value={form.note} onChange={set("note")} maxLength={1000} /></Field>
        {!isNew && target.attrs?.links_note ? (
          <Field label="Заметка из импорта" hint="сотри, если устарела" wide>
            <textarea rows={2} value={form.links_note} onChange={set("links_note")} maxLength={1000} />
          </Field>
        ) : null}
        {isNew ? null : (
          <div className="field field-wide">
            <ConfirmButton className="btn btn-danger" confirm="Удалить пункт? Вещи останутся"
              onConfirm={() => send(() => api(`/targets/${target.id}`, { method: "DELETE" }))}>
              Удалить «{targetLabel(target)}» из плана
            </ConfirmButton>
          </div>
        )}
      </form>
    </Modal>
  );
}
