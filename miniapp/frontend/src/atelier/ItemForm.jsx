import React, { useState } from "react";
import { api } from "./api.js";
import {
  AVAILABILITY, CONDITIONS, PRIORITIES, SEASONS, STATES, TYPES, formFromItem, payloadFromForm,
} from "./logic.js";
import { ConfirmButton, ErrorNote, Field, Modal } from "./ui.jsx";

const options = (map, empty) => [
  empty !== undefined ? <option key="" value="">{empty}</option> : null,
  ...Object.entries(map).map(([value, label]) => <option key={value} value={value}>{label}</option>),
];

/** Create (item = null) or edit an item: every obraz_items field except the photo. */
export default function ItemForm({ item, defaults, riskTags, onClose, onSaved, onDeleted }) {
  const isNew = !item;
  const [form, setForm] = useState(() => formFromItem(item, defaults));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const toggleSeason = (code) => setForm((f) => ({
    ...f, seasons: f.seasons.includes(code) ? f.seasons.filter((s) => s !== code) : [...f.seasons, code],
  }));

  async function submit(e) {
    e.preventDefault();
    const { payload, link, error: problem } = payloadFromForm(form, { isNew });
    if (problem) return setError(problem);
    setBusy(true);
    setError("");
    try {
      const saved = await api(isNew ? "/items" : `/items/${item.id}`, { method: isNew ? "POST" : "PATCH", body: payload });
      let notice = "";
      if (link) {
        // the item is already saved: a failed link must not make her type everything again
        try { await api(`/items/${saved.id}/links`, { method: "POST", body: link }); }
        catch (err) { notice = `Вещь сохранена, но ссылка не добавилась: ${err.message}`; }
      }
      await onSaved(saved.id, notice);
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
    return undefined;
  }

  const footer = (
    <div className="row">
      <button type="submit" form="item-form" className="btn btn-fill grow" disabled={busy}>{isNew ? "Добавить" : "Сохранить"}</button>
      <button type="button" className="btn btn-line" onClick={onClose}>Отмена</button>
    </div>
  );

  return (
    <Modal title={isNew ? "Новая вещь" : "Правка вещи"} onClose={onClose} footer={footer} dismissable={false}>
      <form id="item-form" className="form-grid" onSubmit={submit} noValidate>
        <ErrorNote>{error}</ErrorNote>
        <Field label="Название" wide><input value={form.name} onChange={set("name")} maxLength={200} required autoFocus={isNew && !form.link_url} /></Field>
        <Field label="Тип"><select value={form.type} onChange={set("type")}>{options(TYPES)}</select></Field>
        <Field label="Где она"><select value={form.state} onChange={set("state")}>{options(STATES)}</select></Field>
        {form.state === "wishlist"
          ? <Field label="Приоритет"><select value={form.priority} onChange={set("priority")}>{options(PRIORITIES, "не задан")}</select></Field>
          : <Field label="Состояние"><select value={form.condition} onChange={set("condition")}>{options(CONDITIONS, "по умолчанию")}</select></Field>}
        <Field label="Наличие" hint="для косметики и расходников"><select value={form.availability} onChange={set("availability")}>{options(AVAILABILITY, "не отслеживать")}</select></Field>
        <Field label="Бренд"><input value={form.brand} onChange={set("brand")} maxLength={120} /></Field>
        <Field label="Цвет" hint="словом или #rrggbb"><input value={form.color} onChange={set("color")} maxLength={80} /></Field>
        <Field label="Цена покупки, ₽"><input inputMode="decimal" value={form.purchase_price} onChange={set("purchase_price")} /></Field>
        <Field label="Дата покупки"><input type="date" value={form.purchased_on} onChange={set("purchased_on")} /></Field>
        <fieldset className="field field-wide">
          <legend>Сезон (пусто — круглый год)</legend>
          <div className="checks">
            {Object.entries(SEASONS).map(([code, label]) => (
              <label key={code} className="check"><input type="checkbox" checked={form.seasons.includes(code)} onChange={() => toggleSeason(code)} /> {label}</label>
            ))}
          </div>
        </fieldset>
        <Field label="Кот-риск" hint="теги через запятую" wide><input value={form.cat_risk} onChange={set("cat_risk")} list="risk-tags" /></Field>
        <datalist id="risk-tags">{riskTags.map((tag) => <option key={tag} value={tag} />)}</datalist>
        <Field label="Как носить" wide><textarea rows={3} value={form.wear_notes} onChange={set("wear_notes")} maxLength={2000} /></Field>
        <Field label="Уход" wide><textarea rows={3} value={form.care_notes} onChange={set("care_notes")} maxLength={2000} /></Field>
        <Field label="Почему эта" hint="критерии выбора" wide><textarea rows={2} value={form.why_this} onChange={set("why_this")} maxLength={2000} /></Field>
        <Field label="Как использую" wide><textarea rows={2} value={form.usage_notes} onChange={set("usage_notes")} maxLength={2000} /></Field>
        <Field label="Заметки" wide><textarea rows={2} value={form.notes} onChange={set("notes")} maxLength={4000} /></Field>
        {isNew ? (
          <>
            <Field label="Ссылка на магазин" wide><input type="url" inputMode="url" placeholder="https://…" value={form.link_url} onChange={set("link_url")} /></Field>
            <Field label="Магазин"><input value={form.link_shop} onChange={set("link_shop")} /></Field>
            <Field label="Цена по ссылке, ₽"><input inputMode="decimal" value={form.link_price} onChange={set("link_price")} /></Field>
          </>
        ) : (
          <div className="field field-wide">
            <ConfirmButton className="btn btn-danger" confirm="Точно удалить? Это насовсем"
              onConfirm={async () => {
                try { await api(`/items/${item.id}`, { method: "DELETE" }); await onDeleted(); }
                catch (err) { setError(err.message); }
              }}>
              Удалить вещь
            </ConfirmButton>
          </div>
        )}
      </form>
    </Modal>
  );
}
