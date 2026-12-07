import React, { useState } from "react";
import { api } from "./api.js";
import {
  AVAILABILITY, CONDITIONS, PRIORITIES, SEASONS, STATES, TYPES, bucketOf, day, historyOf, isHttpUrl, money,
  parsePrice, priceOf, shopFromUrl, today,
} from "./logic.js";
import { ConfirmButton, Dot, ErrorNote, Field, Icon } from "./ui.jsx";

function Block({ label, children }) {
  return (
    <div className="block">
      <div className="label">{label}</div>
      {children}
    </div>
  );
}

function LinkForm({ initial, onSave, onCancel }) {
  const [form, setForm] = useState({
    url: initial?.url || "", shop: initial?.shop || "",
    price: initial?.price === null || initial?.price === undefined ? "" : String(initial.price),
  });
  const [error, setError] = useState("");
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });
  async function submit(e) {
    e.preventDefault();
    if (!isHttpUrl(form.url)) return setError("Ссылка должна начинаться с https://");
    const price = parsePrice(form.price);
    if (Number.isNaN(price)) return setError("Цена — только число");
    try {
      await onSave({ url: form.url.trim(), shop: form.shop.trim() || shopFromUrl(form.url) || null, price, checked_on: today() });
    } catch (err) { setError(err.message); }
    return undefined;
  }
  return (
    <form className="inline-form" onSubmit={submit}>
      <Field label="Ссылка" wide><input type="url" inputMode="url" value={form.url} onChange={set("url")} placeholder="https://…" autoFocus /></Field>
      <Field label="Магазин"><input value={form.shop} onChange={set("shop")} /></Field>
      <Field label="Цена, ₽"><input inputMode="decimal" value={form.price} onChange={set("price")} /></Field>
      <ErrorNote>{error}</ErrorNote>
      <div className="row">
        <button type="submit" className="btn btn-fill">Сохранить</button>
        <button type="button" className="btn btn-quiet" onClick={onCancel}>Отмена</button>
      </div>
    </form>
  );
}

function Links({ item, changed }) {
  const [editing, setEditing] = useState(null);          // "new" | link id | null
  const close = () => setEditing(null);
  const done = async () => { close(); await changed(); };
  return (
    <Block label="Где купить">
      {item.links.map((link) => (editing === link.id ? (
        <LinkForm key={link.id} initial={link} onCancel={close}
          onSave={async (body) => { await api(`/links/${link.id}`, { method: "PATCH", body }); await done(); }} />
      ) : (
        <div className="link-row" key={link.id}>
          <a href={link.url} target="_blank" rel="noopener noreferrer">
            <span className="link-shop">{link.shop || shopFromUrl(link.url)} <Icon name="external" size={14} /></span>
            <span className="meta">{money(link.price)}{link.checked_on ? ` · проверено ${day(link.checked_on)}` : ""}</span>
          </a>
          <button type="button" className="icon-btn" aria-label="Изменить ссылку" onClick={() => setEditing(link.id)}><Icon name="edit" size={18} /></button>
          <ConfirmButton className="icon-btn" label="Удалить ссылку" confirm="Удалить?"
            onConfirm={async () => { await api(`/links/${link.id}`, { method: "DELETE" }); await changed(); }}>
            <Icon name="trash" size={18} />
          </ConfirmButton>
        </div>
      )))}
      {editing === "new" ? (
        <LinkForm onCancel={close}
          onSave={async (body) => { await api(`/items/${item.id}/links`, { method: "POST", body }); await done(); }} />
      ) : (
        <button type="button" className="btn btn-quiet btn-add" onClick={() => setEditing("new")}><Icon name="plus" size={16} /> Ссылка</button>
      )}
    </Block>
  );
}

function Analogs({ item, allItems, changed, onOpen }) {
  const [error, setError] = useState("");
  const taken = new Set([item.id, ...item.analogs.map((a) => a.id)]);
  const candidates = allItems.filter((other) => !taken.has(other.id));
  async function run(call) {
    setError("");
    try { await call(); await changed(); } catch (err) { setError(err.message); }
  }
  return (
    <Block label="Аналоги">
      {item.analogs.map((analog) => (
        <div className="analog-row" key={analog.id}>
          <button type="button" className="tag tag-accent" onClick={() => onOpen(analog.id)}>{analog.name}</button>
          <button type="button" className="icon-btn" aria-label={`Убрать аналог «${analog.name}»`}
            onClick={() => run(() => api(`/items/${item.id}/analogs/${analog.id}`, { method: "DELETE" }))}>
            <Icon name="close" size={18} />
          </button>
        </div>
      ))}
      {item.analog_of.length ? (
        <div className="tags">
          <span className="meta">аналог для:</span>
          {item.analog_of.map((other) => <button type="button" className="tag" key={other.id} onClick={() => onOpen(other.id)}>{other.name}</button>)}
        </div>
      ) : null}
      {candidates.length ? (
        <select className="select-add" aria-label="Добавить аналог" value=""
          onChange={(e) => e.target.value && run(() => api(`/items/${item.id}/analogs/${e.target.value}`, { method: "PUT" }))}>
          <option value="">+ добавить аналог…</option>
          {candidates.map((other) => <option key={other.id} value={other.id}>{other.name}</option>)}
        </select>
      ) : (!item.analogs.length && !item.analog_of.length ? <div className="meta">Нужна ещё одна вещь, чтобы связать</div> : null)}
      <ErrorNote>{error}</ErrorNote>
    </Block>
  );
}

export function CardActions({ onEdit }) {
  return (
    <div className="card-actions">
      <button type="button" className="btn btn-fill" disabled aria-describedby="worn-soon">
        Надела <span className="soon" id="worn-soon">скоро</span>
      </button>
      <button type="button" className="btn btn-line" onClick={onEdit}>Править</button>
    </div>
  );
}

/** `item` is the full card from GET /items/{id} (links, analogs, analog_of). */
export default function ItemCard({ item, allItems, changed, onOpen }) {
  const bucket = bucketOf(item);
  const texts = [["Как носить", item.wear_notes], ["Уход", item.care_notes], ["Почему эта", item.why_this],
    ["Как использую", item.usage_notes], ["Заметки", item.notes]].filter(([, text]) => text);
  const facts = [item.brand, item.color, item.seasons.map((s) => SEASONS[s]).join(", ")].filter(Boolean);
  return (
    <div className="item-card">
      <div className="item-head">
        <Dot color={item.color} size={44} />
        <div className="min0">
          <h2>{item.name}</h2>
          <div className="label accent">{TYPES[item.type]} · {money(priceOf(item))}</div>
        </div>
      </div>
      <div className="tags">
        <span className="tag">{item.state === "owned" ? CONDITIONS[bucket] : STATES[item.state]}</span>
        {item.availability ? <span className={`tag status-${item.availability}`}>{AVAILABILITY[item.availability]}</span> : null}
        {item.priority ? <span className="tag">приоритет: {PRIORITIES[item.priority]}</span> : null}
      </div>
      {facts.length ? <div className="meta">{facts.join(" · ")}</div> : null}
      {texts.map(([label, text]) => <Block key={label} label={label}><p>{text}</p></Block>)}
      <Block label="Кот-риск">
        <div className="tags">
          {(item.cat_risk.length ? item.cat_risk : ["без риска"]).map((tag) => <span className="tag" key={tag}>{tag}</span>)}
        </div>
      </Block>
      <Links item={item} changed={changed} />
      <Analogs item={item} allItems={allItems} changed={changed} onOpen={onOpen} />
      <Block label="История">
        {historyOf(item).map((row) => (
          <div className="history-row" key={row.what}><span className="accent">{row.what}</span> <span>· {row.when}</span></div>
        ))}
      </Block>
    </div>
  );
}
