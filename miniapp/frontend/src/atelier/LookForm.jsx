import React, { useState } from "react";
import { api } from "./api.js";
import { ALL_YEAR, SEASONS, formFromLook, lookPayload, targetCandidates } from "./logic.js";
import Select, { choices } from "./Select.jsx";
import { ConfirmButton, ErrorNote, Field, Icon, Modal } from "./ui.jsx";

/** One line of the formula: her thing, a purchase number or words; it moves up, down or out. */
function EntryRow({ entry, index, count, names, onChange, onMove, onRemove }) {
  const name = entry.item_id ? names.get(entry.item_id) || "вещь" : entry.purchase_no ? `покупка № ${entry.purchase_no}` : "";
  return (
    <li className="entry-edit">
      <span className="grow min0">
        {name ? <span className="line-name">{name}</span> : null}
        <input aria-label={name ? `Пояснение к «${name}»` : `Вещь ${index + 1} словами`} value={entry.free_text} maxLength={300}
          placeholder={name ? "пояснение, если нужно" : "например: чёрные ботинки"}
          onChange={(e) => onChange({ ...entry, free_text: e.target.value })} />
      </span>
      <button type="button" className="icon-btn flip" aria-label="Выше" disabled={index === 0} onClick={() => onMove(-1)}>
        <Icon name="down" size={16} />
      </button>
      <button type="button" className="icon-btn" aria-label="Ниже" disabled={index === count - 1} onClick={() => onMove(1)}>
        <Icon name="down" size={16} />
      </button>
      <button type="button" className="icon-btn" aria-label="Убрать из образа" onClick={onRemove}><Icon name="close" size={16} /></button>
    </li>
  );
}

/** Make (look = null) or change a look: its words and its formula. A formula changed here is hers: the import
 *  no longer changes it. */
export default function LookForm({ look, items, onClose, onSaved }) {
  const isNew = !look;
  const [form, setForm] = useState(() => formFromLook(look));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const names = new Map(items.map((i) => [i.id, i.name]));
  const taken = { counted: form.entries.filter((e) => e.item_id).map((e) => ({ id: e.item_id })), buy: [] };
  const candidates = targetCandidates(taken, items);
  const entries = (change) => setForm((f) => ({ ...f, entries: change(f.entries) }));
  const move = (index, step) => entries((list) => {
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
    const { body, error: problem } = lookPayload(form);
    if (problem) return setError(problem);
    return send(() => api(isNew ? "/looks" : `/looks/${look.id}`, { method: isNew ? "POST" : "PATCH", body }));
  }

  const footer = (
    <div className="row">
      <button type="submit" form="look-form" className="btn btn-fill grow" disabled={busy}>{isNew ? "Добавить" : "Сохранить"}</button>
      <button type="button" className="btn btn-line" onClick={onClose}>Отмена</button>
    </div>
  );
  return (
    <Modal title={isNew ? "Новый образ" : "Правка образа"} onClose={onClose} footer={footer} dismissable={false}>
      <form id="look-form" className="form-grid" onSubmit={submit} noValidate>
        <ErrorNote>{error}</ErrorNote>
        <Field label="Название" wide><input value={form.title} onChange={set("title")} maxLength={200} required autoFocus={isNew} /></Field>
        <Field label="Сценарий" hint="куда: город, работа, бар…" wide><textarea rows={2} value={form.scenario} onChange={set("scenario")} maxLength={1000} /></Field>
        <Select label="Сезон" wide multiple value={form.seasons} onChange={(seasons) => setForm((f) => ({ ...f, seasons }))} placeholder="не задан"
          options={choices(SEASONS)} action={{ label: "круглый год", onSelect: () => setForm((f) => ({ ...f, seasons: ALL_YEAR })) }} />
        <Field label="Погода"><input value={form.weather} onChange={set("weather")} maxLength={200} /></Field>
        <div className="field field-wide">
          <span className="label">Что входит</span>
          {form.entries.length ? (
            <ol className="entries">
              {form.entries.map((entry, index) => (
                <EntryRow key={`${index}-${entry.item_id || entry.purchase_no || "t"}`} entry={entry} index={index} count={form.entries.length} names={names}
                  onChange={(next) => entries((list) => list.map((e, i) => (i === index ? next : e)))}
                  onMove={(step) => move(index, step)} onRemove={() => entries((list) => list.filter((_, i) => i !== index))} />
              ))}
            </ol>
          ) : <p className="muted">Пока пусто.</p>}
          <div className="row">
            {candidates.length ? (
              <Select label="Добавить вещь" quietLabel value="" placeholder="+ вещь из гардероба…"
                options={candidates.map((i) => ({ value: String(i.id), label: i.state === "wishlist" ? `${i.name} · вишлист` : i.name }))}
                onChange={(id) => entries((list) => [...list, { item_id: Number(id), free_text: "" }])} />
            ) : null}
            <button type="button" className="btn btn-quiet" onClick={() => entries((list) => [...list, { free_text: "" }])}>
              <Icon name="plus" size={16} /> словами
            </button>
          </div>
        </div>
        <Field label="Заметки" wide><textarea rows={3} value={form.notes} onChange={set("notes")} maxLength={8000} /></Field>
        {isNew ? null : (
          <div className="field field-wide">
            <ConfirmButton className="btn btn-danger" confirm="Удалить образ? Вещи останутся"
              onConfirm={() => send(() => api(`/looks/${look.id}`, { method: "DELETE" }))}>
              Удалить образ
            </ConfirmButton>
          </div>
        )}
      </form>
    </Modal>
  );
}
