import React, { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import {
  AVAILABILITY, CONDITIONS, PRIORITIES, SEASONS, STATES, TYPES, addTags, formFromItem, payloadFromForm,
} from "./logic.js";
import Select, { choices } from "./Select.jsx";
import { ConfirmButton, ErrorNote, Field, Modal } from "./ui.jsx";

/** Cat-risk tags: picked from the ones already used, or typed as a new one. */
function CatRisk({ value, known, onChange }) {
  const [typing, setTyping] = useState(false);
  const [text, setText] = useState("");
  const input = useRef(null);
  useEffect(() => {
    if (!typing) return undefined;
    const timer = setTimeout(() => input.current?.focus(), 0);      // after the dropdown has gone
    return () => clearTimeout(timer);
  }, [typing]);
  function add() {
    onChange(addTags(value, text));
    setText("");
    setTyping(false);
  }
  return (
    <>
      <Select label="Кот-риск" wide multiple value={value} onChange={onChange} placeholder="без риска" emptyText="Тегов пока нет"
        options={addTags(known, value.join(",")).map((tag) => ({ value: value.find((v) => v.toLowerCase() === tag.toLowerCase()) || tag, label: tag }))}
        action={{ label: "+ новый тег", onSelect: () => setTyping(true) }} />
      {typing ? (
        <div className="field field-wide">
          <label htmlFor="new-tag">Новый тег</label>
          <div className="row nowrap">
            <input id="new-tag" ref={input} className="grow" value={text} maxLength={60} onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
            <button type="button" className="btn btn-line" onClick={add}>Добавить тег</button>
          </div>
        </div>
      ) : null}
    </>
  );
}

/** Create (item = null) or edit an item: every obraz_items field except the photo. */
export default function ItemForm({ item, defaults, riskTags, onClose, onSaved, onDeleted }) {
  const isNew = !item;
  const [form, setForm] = useState(() => formFromItem(item, defaults));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const choose = (key) => (value) => setForm((f) => ({ ...f, [key]: value }));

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
        <Select label="Тип" value={form.type} onChange={choose("type")} options={choices(TYPES)} />
        <Select label="Где она" value={form.state} onChange={choose("state")} options={choices(STATES)} />
        {form.state === "wishlist"
          ? <Select key="priority" label="Приоритет" value={form.priority} onChange={choose("priority")} placeholder="не задан" options={choices(PRIORITIES, "не задан")} />
          : <Select key="condition" label="Состояние" value={form.condition} onChange={choose("condition")} placeholder="по умолчанию" options={choices(CONDITIONS, "по умолчанию")} />}
        <Select label="Наличие" hint="для косметики и расходников" value={form.availability} onChange={choose("availability")}
          placeholder="не отслеживать" options={choices(AVAILABILITY, "не отслеживать")} />
        <Field label="Бренд"><input value={form.brand} onChange={set("brand")} maxLength={120} /></Field>
        <Field label="Цвет" hint="словом или #rrggbb"><input value={form.color} onChange={set("color")} maxLength={80} /></Field>
        <Field label="Цена покупки, ₽"><input inputMode="decimal" value={form.purchase_price} onChange={set("purchase_price")} /></Field>
        <Field label="Дата покупки"><input type="date" value={form.purchased_on} onChange={set("purchased_on")} /></Field>
        <Select label="Сезон" wide multiple value={form.seasons} onChange={choose("seasons")} placeholder="круглый год" options={choices(SEASONS)} />
        <CatRisk value={form.cat_risk} known={riskTags} onChange={choose("cat_risk")} />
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
