import React, { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import {
  ALL_YEAR, AREAS, AVAILABILITY, CURRENCIES, CONDITIONS, PLACES, PRIORITIES, ROLES, SEASONS, STATES, TYPES, addTags,
  formFromItem, payloadFromForm, showsCare, similarQuery,
} from "./logic.js";
import ColorPicker from "./ColorPicker.jsx";
import Material from "./Material.jsx";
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
export default function ItemForm({ item, defaults, riskTags, materials, onClose, onSaved, onDeleted, onOpenItem }) {
  const isNew = !item;
  const [form, setForm] = useState(() => formFromItem(item, defaults));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [similar, setSimilar] = useState(null);          // things like this one, shown once before a new one is added
  const [checkedFor, setCheckedFor] = useState("");      // the query they were shown for: «add anyway» holds for it
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const choose = (key) => (value) => setForm((f) => ({ ...f, [key]: value }));

  async function submit(e) {
    e.preventDefault();
    const { payload, link, error: problem } = payloadFromForm(form, { isNew });
    if (problem) return setError(problem);
    setBusy(true);
    setError("");
    const query = isNew ? similarQuery(form) : "";
    if (query && query !== checkedFor) {
      try {
        const found = (await api(`/items/similar${query}`)).items;
        setCheckedFor(query);
        if (found.length) { setSimilar(found); setBusy(false); return undefined; }
      } catch { /* the warning is a help only: a failed check does not stop the save */ }
    }
    setSimilar(null);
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
      <button type="submit" form="item-form" className="btn btn-fill grow" disabled={busy}>
        {isNew ? (similar ? "Всё равно добавить" : "Добавить") : "Сохранить"}
      </button>
      <button type="button" className="btn btn-line" onClick={onClose}>Отмена</button>
    </div>
  );

  return (
    <Modal title={isNew ? "Новая вещь" : "Правка вещи"} onClose={onClose} footer={footer} dismissable={false}>
      <form id="item-form" className="form-grid" onSubmit={submit} noValidate>
        <ErrorNote>{error}</ErrorNote>
        {similar ? (
          <div className="field field-wide similar" role="alert">
            <span className="label accent">Похожее уже есть</span>
            {similar.map((thing) => (
              <div className="row nowrap" key={thing.id}>
                <span className="grow min0 line-name">{thing.name}<span className="meta"> · {STATES[thing.state]}</span></span>
                {onOpenItem ? <button type="button" className="btn btn-line" onClick={() => onOpenItem(thing.id)}>Открыть</button> : null}
              </div>
            ))}
            <span className="meta">Если это другая вещь, нажми «Всё равно добавить».</span>
          </div>
        ) : null}
        <Field label="Название" wide><input value={form.name} onChange={set("name")} maxLength={200} required autoFocus={isNew && !form.link_url} /></Field>
        <Select label="Тип" value={form.type} onChange={choose("type")} options={choices(TYPES)} />
        <Select label="Где она" value={form.state} onChange={choose("state")} options={choices(STATES)} />
        {form.state === "wishlist"
          ? <Select key="priority" label="Приоритет" value={form.priority} onChange={choose("priority")} placeholder="не задан" options={choices(PRIORITIES, "не задан")} />
          : null}
        {form.state === "owned" || form.state === "archived"
          ? <Select key="condition" label="Состояние" value={form.condition} onChange={choose("condition")} placeholder="по умолчанию" options={choices(CONDITIONS, "по умолчанию")} />
          : null}
        {(form.state === "owned" || form.state === "archived") && form.condition === "selling" ? (
          <>
            <Field label="Цена продажи"><input inputMode="decimal" value={form.sale_price} onChange={set("sale_price")} /></Field>
            <Select label="Валюта продажи" value={form.sale_currency} onChange={choose("sale_currency")} options={choices(CURRENCIES)} />
            <Field label="Где выставлена" hint="площадка или кому" wide><input value={form.sale_where} onChange={set("sale_where")} maxLength={120} /></Field>
          </>
        ) : null}
        <Select label="Роль" value={form.role} onChange={choose("role")} placeholder="не задана" options={choices(ROLES, "не задана")} />
        <Select label="Наличие" hint="для косметики и расходников" value={form.availability} onChange={choose("availability")}
          placeholder="не отслеживать" options={choices(AVAILABILITY, "не отслеживать")} />
        <Field label="Бренд"><input value={form.brand} onChange={set("brand")} maxLength={120} /></Field>
        <ColorPicker value={form.color_category} onChange={choose("color_category")}
          hint={form.color_category ? undefined : "не выбран: возьму из оттенка при сохранении"} />
        <Field label="Оттенок, узор" hint="как есть: «графит (асфальт)», «в бордовую клетку»"><input value={form.color} onChange={set("color")} maxLength={80} /></Field>
        <Field label="Размер"><input value={form.size} onChange={set("size")} maxLength={60} /></Field>
        <Material value={form.material} known={materials} onChange={choose("material")} />
        <Field label="Состав" hint="проценты, плотность" wide><textarea rows={2} value={form.composition} onChange={set("composition")} maxLength={8000} /></Field>
        <Field label="Цена покупки"><input inputMode="decimal" value={form.purchase_price} onChange={set("purchase_price")} /></Field>
        <Select label="Валюта" value={form.currency} onChange={choose("currency")} options={choices(CURRENCIES)} />
        <Field label="Дата покупки"><input type="date" value={form.purchased_on} onChange={set("purchased_on")} /></Field>
        {form.state === "wishlist"
          ? <Field label="Номер покупки" hint="по нему образы находят вещь"><input inputMode="numeric" value={form.purchase_no} onChange={set("purchase_no")} /></Field> : null}
        {showsCare(form) ? (
          <>
            <Select label="Область" wide multiple value={form.areas} onChange={choose("areas")} placeholder="не задана"
              options={addTags(AREAS, form.areas.join(",")).map((area) => ({ value: area, label: area }))} />
            <Field label="Объём"><input value={form.volume} onChange={set("volume")} maxLength={60} /></Field>
            <Field label="Частота"><input value={form.usage_frequency} onChange={set("usage_frequency")} maxLength={120} /></Field>
            <Field label="Вскрыто"><input type="date" value={form.opened_on} onChange={set("opened_on")} /></Field>
            <Field label="Годен до"><input type="date" value={form.expires_on} onChange={set("expires_on")} /></Field>
            <Field label="Порядок в рутине"><input inputMode="numeric" value={form.routine_order} onChange={set("routine_order")} /></Field>
            <Field label="Хватает на, раз" hint="по галочкам в уходе: ближе к концу встанет в «Заканчивается»">
              <input inputMode="numeric" value={form.uses_per_pack} onChange={set("uses_per_pack")} />
            </Field>
          </>
        ) : null}
        <Select label="Сезон" wide multiple value={form.seasons} onChange={choose("seasons")} placeholder="не задан" options={choices(SEASONS)}
          action={{ label: "круглый год", onSelect: () => choose("seasons")(ALL_YEAR) }} />
        <Select label="Где носить" wide multiple value={form.places} onChange={choose("places")} placeholder="везде" options={choices(PLACES)} />
        <CatRisk value={form.cat_risk} known={riskTags} onChange={choose("cat_risk")} />
        <Field label="Как носить" wide><textarea rows={3} value={form.wear_notes} onChange={set("wear_notes")} maxLength={2000} /></Field>
        <Field label="Уход" wide><textarea rows={3} value={form.care_notes} onChange={set("care_notes")} maxLength={2000} /></Field>
        <Field label="Почему эта" hint="критерии выбора" wide><textarea rows={2} value={form.why_this} onChange={set("why_this")} maxLength={2000} /></Field>
        <Field label="Как использую" wide><textarea rows={2} value={form.usage_notes} onChange={set("usage_notes")} maxLength={2000} /></Field>
        <Field label="Когда менять" wide><textarea rows={2} value={form.replace_when} onChange={set("replace_when")} maxLength={1000} /></Field>
        <Field label="Заметки" wide><textarea rows={2} value={form.notes} onChange={set("notes")} maxLength={4000} /></Field>
        {isNew ? (
          <>
            <Field label="Ссылка на магазин" wide><input type="url" inputMode="url" placeholder="https://…" value={form.link_url} onChange={set("link_url")} /></Field>
            <Field label="Магазин"><input value={form.link_shop} onChange={set("link_shop")} /></Field>
            <Field label="Цена по ссылке"><input inputMode="decimal" value={form.link_price} onChange={set("link_price")} /></Field>
            <Select label="Валюта по ссылке" value={form.link_currency} onChange={choose("link_currency")} options={choices(CURRENCIES)} />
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
