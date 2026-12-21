import React, { useState } from "react";
import { GROUPS, PLACES, TYPES, bucketOf, placesOf, bucketsOf, costText, gapsOf, gapsWord, newItemIn, pagesOf, saleText } from "../logic.js";
import { Empty, Icon, PageTitle, SubNav, Thumb } from "../ui.jsx";

export function ItemRow({ item, selected, onSelect, children }) {
  const gaps = gapsOf(item).length;
  return (
    <button type="button" className={selected ? "item-row selected" : "item-row"} aria-current={selected || undefined} onClick={() => onSelect(item.id)}>
      <Thumb item={item} photoSize={40} />
      <span className="grow min0">
        <span className="line-name">{item.name}</span>
        {placesOf(item).length ? (
          <span className="place-tags">{placesOf(item).map((p) => <span key={p} className={`place-tag place-${p}`}>{PLACES[p] || p}</span>)}</span>
        ) : null}
        <span className="line-sub label">{[TYPES[item.type], item.brand].filter(Boolean).join(" · ")}</span>
        {saleText(item) ? <span className="line-sub">продаю: {saleText(item)}</span> : null}
        {children}
        {gaps ? <span className="gap-count">{gapsWord(gaps)}</span> : null}
      </span>
      <span className="price">{costText(item.cost)}</span>
    </button>
  );
}

/** Clothes and the rest, jewellery and perfume, care: one tap apart on any screen width. */
function SectionTabs({ group }) {
  const parts = [["", "#/items", "Одежда, обувь, аксессуары"], ["jewelry", "#/items/jewelry", GROUPS.jewelry.title], ["care", "#/items/care", GROUPS.care.title]];
  return (
    <div className="chips scroll-x" role="group" aria-label="Что показать">
      {parts.map(([code, href, title]) => <a key={code || "all"} className="chip" href={href} aria-current={group === code ? "page" : undefined}>{title}</a>)}
    </div>
  );
}

/** `items` are already filtered; `total` is the count before the sidebar filters. */
export default function Items({ items, total, group, filtered, selectedId, onSelect, onAdd, onReset }) {
  const [only, setOnly] = useState("");                  // status chip
  const [open, setOpen] = useState({ in_use: true });
  const grouped = bucketsOf(group).map((b) => ({ ...b, rows: items.filter((i) => bucketOf(i) === b.key) }));
  const filled = grouped.filter((g) => g.rows.length);
  const shown = only ? grouped.filter((g) => g.key === only) : filled;
  // a search, a chip or a single non-empty section opens what it found
  const isOpen = (key) => (only || filtered || filled.length === 1 ? open[key] !== false : Boolean(open[key]));

  return (
    <>
      <PageTitle>Гардероб</PageTitle>
      <SubNav label="Гардероб" pages={pagesOf("wardrobe")} current="items" />
      <SectionTabs group={group} />
      {total === 0 ? (
        <Empty title={group ? "В этом разделе пока пусто" : "Вещей пока нет"}
          action={<button type="button" className="btn btn-fill" onClick={() => onAdd(newItemIn(group))}>
            {group ? "Добавить вещь" : "Добавить первую вещь"}
          </button>}>
          {group ? `Здесь только: ${GROUPS[group].types.map((type) => TYPES[type]).join(", ")}.`
            : "Одежда, обувь, украшения, аксессуары и парфюм. Уход и гигиена — в соседнем разделе «Уход»."}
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
