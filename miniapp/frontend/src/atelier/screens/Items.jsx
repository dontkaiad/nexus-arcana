import React, { useState } from "react";
import { BUCKETS, GROUPS, TYPES, bucketOf, costText, gapsOf, gapsWord, isHttpUrl, shopFromUrl } from "../logic.js";
import { Dot, Empty, ErrorNote, Icon, PageTitle } from "../ui.jsx";

export function ItemRow({ item, selected, onSelect, children }) {
  const gaps = gapsOf(item).length;
  return (
    <button type="button" className={selected ? "item-row selected" : "item-row"} aria-current={selected || undefined} onClick={() => onSelect(item.id)}>
      <Dot color={item.color} />
      <span className="grow min0">
        <span className="line-name">{item.name}</span>
        <span className="line-sub label">{[TYPES[item.type], item.brand].filter(Boolean).join(" · ")}</span>
        {children}
        {gaps ? <span className="gap-count">{gapsWord(gaps)}</span> : null}
      </span>
      <span className="price">{costText(item.cost)}</span>
    </button>
  );
}

function AddByLink({ onAdd }) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  function submit(e) {
    e.preventDefault();
    if (!isHttpUrl(url)) return setError("Вставь ссылку, начинающуюся с https://");
    setError("");
    onAdd({ link_url: url.trim(), link_shop: shopFromUrl(url) });
    return setUrl("");
  }
  return (
    <form className="add-link only-desktop" onSubmit={submit} noValidate>
      <label htmlFor="add-link" className="label">Добавить вещь по ссылке</label>
      <div className="row">
        <input id="add-link" type="url" className="grow mono" placeholder="https://…" value={url} onChange={(e) => setUrl(e.target.value)} />
        <button type="submit" className="btn btn-accent-line"><Icon name="right" size={16} /> Добавить</button>
      </div>
      <ErrorNote>{error}</ErrorNote>
    </form>
  );
}

/** `items` are already filtered; `total` is the count before the sidebar filters. */
export default function Items({ items, total, group, filtered, selectedId, onSelect, onAdd, onReset }) {
  const [only, setOnly] = useState("");                  // status chip
  const [open, setOpen] = useState({ in_use: true });
  const grouped = BUCKETS.map((b) => ({ ...b, rows: items.filter((i) => bucketOf(i) === b.key) }));
  const filled = grouped.filter((g) => g.rows.length);
  const shown = only ? grouped.filter((g) => g.key === only) : filled;
  // a search, a chip or a single non-empty section opens what it found
  const isOpen = (key) => (only || filtered || filled.length === 1 ? open[key] !== false : Boolean(open[key]));

  return (
    <>
      <PageTitle>{group ? GROUPS[group].title : "Вещи"}</PageTitle>
      <AddByLink onAdd={onAdd} />
      {total === 0 ? (
        <Empty title={group ? "В этом разделе пока пусто" : "Вещей пока нет"}
          action={<button type="button" className="btn btn-fill" onClick={() => onAdd(group ? { type: GROUPS[group].types[0] } : {})}>
            {group ? "Добавить вещь" : "Добавить первую вещь"}
          </button>}>
          Одежда, обувь, украшения, парфюм и уход — всё в одном списке.
        </Empty>
      ) : (
        <>
          <div className="chips" role="group" aria-label="Статусы">
            {grouped.map((g) => (
              <button type="button" key={g.key} className="chip" aria-pressed={only === g.key} onClick={() => setOnly(only === g.key ? "" : g.key)}>
                {g.label} <span className="count">{g.rows.length}</span>
              </button>
            ))}
          </div>
          {items.length === 0 ? (
            <Empty title="Ничего не нашлось" action={<button type="button" className="btn btn-line" onClick={onReset}>Сбросить фильтры</button>}>
              Всего здесь вещей: {total}.
            </Empty>
          ) : shown.map((g) => (
            <section key={g.key} aria-label={g.label}>
              <h2 className="fold">
                <button type="button" aria-expanded={isOpen(g.key)} onClick={() => setOpen({ ...open, [g.key]: !isOpen(g.key) })}>
                  <span className="diamond" aria-hidden="true" />
                  <Icon name={isOpen(g.key) ? "down" : "right"} size={18} />
                  <span className="grow">{g.label}</span>
                  <span className="count">{g.rows.length}</span>
                </button>
              </h2>
              {isOpen(g.key) ? (
                <div className="rows">
                  {g.rows.map((item) => <ItemRow key={item.id} item={item} selected={item.id === selectedId} onSelect={onSelect} />)}
                  {!g.rows.length ? <p className="muted">Здесь пусто.</p> : null}
                </div>
              ) : null}
            </section>
          ))}
        </>
      )}
    </>
  );
}
