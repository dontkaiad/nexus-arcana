import React, { useRef, useState } from "react";
import { api, photoFromLink, removePhoto, uploadPhoto } from "./api.js";
import {
  AVAILABILITY, CONDITIONS, CURRENCIES, costText, rateNote, PRIORITIES, ROLES, STATES, TYPES, VERDICTS, bucketOf, day, fieldLabel, gapsOf,
  historyOf, isHttpUrl, placesText, parsePrice, photoProblem, promoText, saleText, seasonsText, shopFromUrl, showValue, targetLabel, targetsOfItem, today, wearFacts,
  wornToday, colorText, itemHex,
} from "./logic.js";
import Select, { choices } from "./Select.jsx";
import { ConfirmButton, Dot, ErrorNote, Field, Icon } from "./ui.jsx";
import Unfilled from "./Unfilled.jsx";

function Block({ label, children }) {
  return (
    <div className="block">
      <div className="label">{label}</div>
      {children}
    </div>
  );
}

const priceText = (value) => (value === null || value === undefined ? "" : String(value));
const byVerdict = (a, b) => Object.keys(VERDICTS).indexOf(a) - Object.keys(VERDICTS).indexOf(b);

/** The verdict on a variant. An unchecked one is only marked where variants are being compared. */
function Verdict({ value, reason, compare }) {
  if (!compare && value === "unchecked" && !reason) return null;
  return (
    <span className="verdict">
      <span className={`badge verdict-${value}`}>{VERDICTS[value]}</span>
      {reason ? <span className="line-sub">{reason}</span> : null}
    </span>
  );
}

/** A shop link, or (`pair`) what is known about an analog: verdict, price, shop. */
function VariantForm({ initial, pair, onSave, onCancel }) {
  const [form, setForm] = useState({
    url: initial?.url || "", shop: initial?.shop || "", price: priceText(initial?.price), currency: initial?.currency || "RUB",
    verdict: initial?.verdict || "unchecked", verdict_reason: initial?.verdict_reason || "", promo_until: initial?.promo_until || "",
  });
  const [error, setError] = useState("");
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });
  async function submit(e) {
    e.preventDefault();
    if (!pair && !isHttpUrl(form.url)) return setError("Ссылка должна начинаться с https://");
    const price = parsePrice(form.price);
    if (Number.isNaN(price)) return setError("Цена — только число");
    const body = { price, currency: form.currency, verdict: form.verdict, verdict_reason: form.verdict_reason.trim() || null };
    // the price date moves only when the price itself changes
    const dated = price !== null && price !== (initial?.price ?? null) ? today() : undefined;
    if (pair) Object.assign(body, { shop: form.shop.trim() || null }, dated ? { price_date: dated } : {});
    else Object.assign(body, { url: form.url.trim(), shop: form.shop.trim() || shopFromUrl(form.url) || null, promo_until: form.promo_until || null }, dated ? { checked_on: dated } : {});
    try { await onSave(body); } catch (err) { setError(err.message); }
    return undefined;
  }
  return (
    <form className="inline-form" onSubmit={submit} aria-label={pair ? "Оценка аналога" : "Вариант покупки"}>
      {pair ? null : <Field label="Ссылка" wide><input type="url" inputMode="url" value={form.url} onChange={set("url")} placeholder="https://…" autoFocus /></Field>}
      <Field label="Магазин"><input value={form.shop} onChange={set("shop")} /></Field>
      <Field label="Цена"><input inputMode="decimal" value={form.price} onChange={set("price")} /></Field>
      <Select label="Валюта" value={form.currency} onChange={(currency) => setForm({ ...form, currency })} options={choices(CURRENCIES)} />
      {pair ? null : <Field label="Акция до" wide><input type="date" value={form.promo_until} onChange={set("promo_until")} /></Field>}
      <Select label="Вердикт" wide value={form.verdict} onChange={(verdict) => setForm({ ...form, verdict })} options={choices(VERDICTS)} />
      <Field label="Почему" wide><input value={form.verdict_reason} onChange={set("verdict_reason")} maxLength={1000} /></Field>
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
  const compare = item.state === "wishlist" || item.state === "rejected";
  return (
    <Block label={compare ? "Варианты: где купить" : "Где купить"}>
      {[...item.links].sort((a, b) => byVerdict(a.verdict, b.verdict)).map((link) => (editing === link.id ? (
        <VariantForm key={link.id} initial={link} onCancel={close}
          onSave={async (body) => { await api(`/links/${link.id}`, { method: "PATCH", body }); await done(); }} />
      ) : (
        <div className="link-row" key={link.id}>
          <a href={link.url} target="_blank" rel="noopener noreferrer" className={link.verdict === "rejected" ? "dimmed" : ""}>
            <span className="link-shop">{link.shop || shopFromUrl(link.url)} <Icon name="external" size={14} /></span>
            <span className="meta">{[costText(link), rateNote(link), link.checked_on ? `цена на ${day(link.checked_on)}` : "", promoText(link.promo_until)].filter(Boolean).join(" · ")}</span>
            <Verdict value={link.verdict} reason={link.verdict_reason} compare={compare} />
          </a>
          <button type="button" className="icon-btn" aria-label="Изменить ссылку" onClick={() => setEditing(link.id)}><Icon name="edit" size={18} /></button>
          <ConfirmButton className="icon-btn" label="Удалить ссылку" confirm="Удалить?"
            onConfirm={async () => { await api(`/links/${link.id}`, { method: "DELETE" }); await changed(); }}>
            <Icon name="trash" size={18} />
          </ConfirmButton>
        </div>
      )))}
      {editing === "new" ? (
        <VariantForm onCancel={close}
          onSave={async (body) => { await api(`/items/${item.id}/links`, { method: "POST", body }); await done(); }} />
      ) : (
        <button type="button" className="btn btn-quiet btn-add" onClick={() => setEditing("new")}><Icon name="plus" size={16} /> Ссылка</button>
      )}
    </Block>
  );
}

function Analogs({ item, allItems, changed, onOpen }) {
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(null);
  const compare = item.state === "wishlist";
  const taken = new Set([item.id, ...item.analogs.map((a) => a.id)]);
  const candidates = allItems.filter((other) => !taken.has(other.id));
  async function run(call) {
    setError("");
    try { await call(); await changed(); } catch (err) { setError(err.message); }
  }
  return (
    <Block label={compare ? "Варианты: аналоги" : "Аналоги"}>
      {[...item.analogs].sort((a, b) => byVerdict(a.pair.verdict, b.pair.verdict)).map((analog) => {
        const facts = [analog.pair.shop, analog.pair.price === null ? "" : costText(analog.pair), rateNote(analog.pair),
          analog.pair.price_date ? `цена на ${day(analog.pair.price_date)}` : ""].filter(Boolean);
        return (
          <div className="variant" key={analog.id}>
            <div className="analog-row">
              <button type="button" className="tag tag-accent" onClick={() => onOpen(analog.id)}>{analog.name}</button>
              <button type="button" className="icon-btn" aria-label={`Оценить аналог «${analog.name}»`}
                onClick={() => setEditing(editing === analog.id ? null : analog.id)}><Icon name="edit" size={18} /></button>
              <button type="button" className="icon-btn" aria-label={`Убрать аналог «${analog.name}»`}
                onClick={() => run(() => api(`/items/${item.id}/analogs/${analog.id}`, { method: "DELETE" }))}>
                <Icon name="close" size={18} />
              </button>
            </div>
            {facts.length ? <div className="meta">{facts.join(" · ")}</div> : null}
            <Verdict value={analog.pair.verdict} reason={analog.pair.verdict_reason} compare={compare} />
            {editing === analog.id ? (
              <VariantForm pair initial={analog.pair} onCancel={() => setEditing(null)}
                onSave={async (body) => { await api(`/items/${item.id}/analogs/${analog.id}`, { method: "PUT", body }); setEditing(null); await changed(); }} />
            ) : null}
          </div>
        );
      })}
      {item.analog_of.length ? (
        <div className="tags">
          <span className="meta">аналог для:</span>
          {item.analog_of.map((other) => <button type="button" className="tag" key={other.id} onClick={() => onOpen(other.id)}>{other.name}</button>)}
        </div>
      ) : null}
      {candidates.length ? (
        <Select label="Добавить аналог" value="" placeholder="+ добавить аналог…"
          options={candidates.map((other) => ({ value: String(other.id), label: other.name }))}
          onChange={(other) => run(() => api(`/items/${item.id}/analogs/${other}`, { method: "PUT" }))} />
      ) : (!item.analogs.length && !item.analog_of.length ? <div className="meta">Нужна ещё одна вещь, чтобы связать</div> : null)}
      <ErrorNote>{error}</ErrorNote>
    </Block>
  );
}

/** Which wardrobe targets the thing counts towards; the owner counts it in or takes it out by hand. */
function Targets({ item, targets, changed }) {
  const [error, setError] = useState("");
  if (!targets.length || !(item.state === "owned" || item.state === "wishlist")) return null;
  const { in: counted, free } = targetsOfItem(targets, item.id);
  const path = (target) => `/targets/${target}/items/${item.id}`;
  async function run(call) {
    setError("");
    try { await call(); await changed(); } catch (err) { setError(err.message); }
  }
  return (
    <Block label="Засчитана в план гардероба">
      {counted.map((target) => (
        <div className="analog-row" key={target.id}>
          <span className="tag tag-accent">{targetLabel(target)}</span>
          <button type="button" className="icon-btn" aria-label={`Не засчитывать в «${targetLabel(target)}»`}
            onClick={() => run(() => api(path(target.id), { method: "DELETE" }))}>
            <Icon name="close" size={18} />
          </button>
        </div>
      ))}
      {free.length ? (
        <Select label="Засчитать в пункт" value="" placeholder="+ засчитать в пункт…"
          options={free.map((target) => ({ value: String(target.id), label: targetLabel(target) }))}
          onChange={(target) => run(() => api(path(target), { method: "PUT" }))} />
      ) : null}
      <ErrorNote>{error}</ErrorNote>
    </Block>
  );
}

/** When the thing was worn; a wrong mark is taken back here. Only for things at hand. */
function Wears({ item, changed }) {
  const [error, setError] = useState("");
  if (item.state !== "owned" || !item.wears) return null;
  async function unmark(wear) {
    setError("");
    try { await api(`/wears/${wear.id}`, { method: "DELETE" }); await changed(); } catch (err) { setError(err.message); }
  }
  return (
    <Block label="Носка">
      {wearFacts(item.wears).map((row) => <div className="history-row" key={row}>{row}</div>)}
      {item.wears.recent.length ? (
        <div className="tags">
          {item.wears.recent.map((wear) => (
            <span className="tag" key={wear.id}>
              {day(wear.worn_on)}
              <button type="button" className="icon-btn icon-btn-small" aria-label={`Убрать отметку за ${day(wear.worn_on)}`} onClick={() => unmark(wear)}>
                <Icon name="close" size={14} />
              </button>
            </span>
          ))}
        </div>
      ) : null}
      <ErrorNote>{error}</ErrorNote>
    </Block>
  );
}

/** The item's photo: from the device (the phone offers the camera) or by a direct link to an image. */
function Photo({ item, changed }) {
  const input = useRef(null);
  const [linking, setLinking] = useState(false);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(call) {
    setError("");
    setBusy(true);
    try { await call(); setLinking(false); setUrl(""); await changed(); } catch (err) { setError(err.message); }
    setBusy(false);
  }
  function picked(e) {
    const file = e.target.files?.[0];
    e.target.value = "";                                  // the same file can be picked again after an error
    if (!file) return;
    const problem = photoProblem(file);
    if (problem) setError(problem);
    else run(() => uploadPhoto(item.id, file));
  }
  function submitLink(e) {
    e.preventDefault();
    if (!isHttpUrl(url)) return setError("Ссылка должна начинаться с https://");
    return run(() => photoFromLink(item.id, url.trim()));
  }
  const has = Boolean(item.photo_public_id);
  return (
    <Block label="Фото">
      {item.photo_url ? <img className="item-photo" src={item.photo_url} alt={item.name} decoding="async" /> : null}
      {has && !item.photo_url ? <div className="meta">Фото есть, но хранилище сейчас не отвечает</div> : null}
      <input ref={input} type="file" accept="image/*" hidden onChange={picked} />
      <div className="row">
        <button type="button" className="btn btn-quiet btn-add" disabled={busy} onClick={() => input.current?.click()}>
          <Icon name="plus" size={16} /> {has ? "Заменить фото" : "Фото"}
        </button>
        <button type="button" className="btn btn-quiet" disabled={busy} onClick={() => { setLinking(!linking); setError(""); }}>По ссылке</button>
        {has ? (
          <ConfirmButton label="Убрать фото" confirm="Убрать?" onConfirm={() => run(() => removePhoto(item.id))}>
            <Icon name="trash" size={16} /> Убрать
          </ConfirmButton>
        ) : null}
      </div>
      {linking ? (
        <form className="inline-form" onSubmit={submitLink} aria-label="Фото по ссылке">
          <Field label="Ссылка на картинку" wide hint="Ссылка на само фото, не на страницу магазина">
            <input type="url" inputMode="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" autoFocus />
          </Field>
          <div className="row">
            <button type="submit" className="btn btn-fill" disabled={busy}>Загрузить</button>
            <button type="button" className="btn btn-quiet" onClick={() => setLinking(false)}>Отмена</button>
          </div>
        </form>
      ) : null}
      {busy ? <div className="meta" role="status">Загружаю…</div> : null}
      <ErrorNote>{error}</ErrorNote>
    </Block>
  );
}

export function CardActions({ item, onEdit, changed, onDeleted }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const owned = item?.state === "owned";
  const done = wornToday(item?.wears);
  async function wear() {
    setBusy(true); setError("");
    try { await api(`/items/${item.id}/wears`, { method: "POST", body: { worn_on: today() } }); await changed(); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  async function remove() {
    setError("");
    try { await api(`/items/${item.id}`, { method: "DELETE" }); await onDeleted(); }
    catch (err) { setError(err.message); }
  }
  return (
    <div className="card-actions">
      {owned ? (
        <button type="button" className="btn btn-fill" disabled={busy || done} onClick={wear}>
          {done ? <><Icon name="check" size={18} /> Надела сегодня</> : "Надела"}
        </button>
      ) : null}
      <button type="button" className="btn btn-line" onClick={onEdit}>Править</button>
      {onDeleted ? (
        <ConfirmButton className="btn btn-danger" label={`Удалить «${item.name}»`} confirm="Удалить насовсем?" onConfirm={remove}>
          <Icon name="trash" size={18} /> Удалить
        </ConfirmButton>
      ) : null}
      <ErrorNote>{error}</ErrorNote>
    </div>
  );
}

/** `item` is the full card from GET /items/{id} (links, analogs, analog_of). */
export default function ItemCard({ item, allItems, targets = [], materials, changed, onOpen }) {
  const bucket = bucketOf(item);
  const texts = [["Как носить", item.wear_notes], ["Уход", item.care_notes], ["Почему эта", item.why_this],
    ["Как использую", item.usage_notes], ["Состав", item.composition], ["Когда менять", item.replace_when], ["Заметки", item.notes]].filter(([, text]) => text);
  const care = [["Область", item.areas.join(", ")], ["Объём", item.volume], ["Частота", item.usage_frequency],
    ["Порядок в рутине", item.routine_order], ["Хватает на", item.uses_per_pack ? `${item.uses_per_pack} раз` : ""], ["Вскрыто", day(item.opened_on)], ["Годен до", day(item.expires_on)]]
    .filter(([, value]) => value);
  const extra = Object.entries(item.attrs || {});
  const facts = [item.brand, colorText(item), item.size ? `размер ${item.size}` : "", item.material, seasonsText(item.seasons), placesText(item) ? `где: ${placesText(item)}` : ""].filter(Boolean);
  return (
    <div className="item-card">
      <div className="item-head">
        <Dot hex={itemHex(item)} size={44} />
        <div className="min0">
          <h2>{item.name}</h2>
          <div className="label accent">{TYPES[item.type]} · {costText(item.cost)}</div>
          {rateNote(item.cost) ? <div className="meta">{rateNote(item.cost)} (ЦБ){item.purchase_price !== null && item.state !== "wishlist" ? ", на день покупки" : ""}</div> : null}
        </div>
      </div>
      <div className="tags">
        <span className="tag">{item.state === "owned" ? CONDITIONS[bucket] : STATES[item.state]}</span>
        {item.availability ? <span className={`tag status-${item.availability}`}>{AVAILABILITY[item.availability]}</span> : null}
        {item.priority ? <span className="tag">приоритет: {PRIORITIES[item.priority]}</span> : null}
        {item.purchase_no ? <span className="tag">покупка № {item.purchase_no}</span> : null}
        {item.role ? <span className="tag">{ROLES[item.role]}</span> : null}
      </div>
      {facts.length ? <div className="meta">{facts.join(" · ")}</div> : null}
      {saleText(item) ? <div className="meta accent">продаю: {saleText(item)}</div> : null}
      <Photo item={item} changed={changed} />
      {care.length ? (
        <Block label="Средство">
          {care.map(([label, value]) => <div className="history-row" key={label}><span className="accent">{label}</span> <span>· {value}</span></div>)}
        </Block>
      ) : null}
      {texts.map(([label, text]) => <Block key={label} label={label}><p className="prewrap">{text}</p></Block>)}
      {extra.length ? (
        <Block label="Дополнительно">
          {extra.map(([key, value]) => <div className="history-row break" key={key}><span className="accent">{fieldLabel(key)}</span> <span>· {showValue(value)}</span></div>)}
        </Block>
      ) : null}
      <Block label="Кот-риск">
        <div className="tags">
          {(item.cat_risk.length ? item.cat_risk : ["без риска"]).map((tag) => <span className="tag" key={tag}>{tag}</span>)}
        </div>
      </Block>
      <Links item={item} changed={changed} />
      <Analogs item={item} allItems={allItems} changed={changed} onOpen={onOpen} />
      <Targets item={item} targets={targets} changed={changed} />
      <Wears item={item} changed={changed} />
      <Block label="История">
        {historyOf(item).map((row) => (
          <div className="history-row" key={row.what}><span className="accent">{row.what}</span> <span>· {row.when}</span></div>
        ))}
      </Block>
      <Unfilled fields={gapsOf(item)} materials={materials} wishlist={item.state === "wishlist"}
        save={async (body) => { await api(`/items/${item.id}`, { method: "PATCH", body }); await changed(); }} />
    </div>
  );
}
