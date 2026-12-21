import React, { useState } from "react";
import { api } from "../api.js";
import { PRIORITIES, costText, pagesOf, shopFromUrl, sumText, totalOf, wishlistOrder } from "../logic.js";
import { Empty, ErrorNote, Icon, PageTitle, SectionTitle, SubNav } from "../ui.jsx";
import { Gap } from "./Overview.jsx";
import { ItemRow } from "./Items.jsx";

/** Candidates decided against: kept so they are not picked up again. */
function Rejected({ items, onSelect }) {
  const [open, setOpen] = useState(false);
  if (!items.length) return null;
  return (
    <section className="panel rejected">
      <button type="button" className="line-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name={open ? "down" : "right"} size={18} />
        <span className="grow">Не бери</span>
        <span className="meta">{items.length}</span>
      </button>
      {open ? items.map((item) => (
        <button type="button" className="line-btn" key={item.id} onClick={() => onSelect(item.id)}>
          <span className="grow min0">
            <span className="line-name">{item.name}</span>
            {item.why_this || item.notes ? <span className="line-sub">{item.why_this || item.notes}</span> : null}
          </span>
        </button>
      )) : null}
    </section>
  );
}

// the capsule is what the plan is about; care, hygiene and perfume are bought again as they run out
const KINDS = [
  { key: "capsule", title: "Капсула", types: ["clothing", "shoes", "accessory", "jewelry"] },
  { key: "supplies", title: "Уход и расходники", types: ["care", "hygiene", "perfume"] },
];

/** One wished thing: its row, its shops, and «Купила», which moves it to the things she has (dated today). */
/** Open plan points first, one line each: what is missing and what waits for it here. */
function PlanGaps({ targets }) {
  const open = targets.filter((t) => t.have < t.target_qty);
  if (!open.length) return null;
  return (
    <section className="panel" aria-label="Не хватает по плану">
      <SectionTitle aside={<a className="meta" href="#/plan">весь план</a>}>Не хватает по плану</SectionTitle>
      {open.slice(0, 6).map((target) => <Gap key={target.id} target={target} />)}
      {open.length > 6 ? <a className="more" href="#/plan">Ещё пунктов: {open.length - 6}</a> : null}
    </section>
  );
}

function Wish({ item, selectedId, onSelect, changed }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function bought() {
    setBusy(true); setError("");
    try { await api(`/items/${item.id}`, { method: "PATCH", body: { state: "owned" } }); await changed(); }
    catch (err) { setError(err.message); setBusy(false); }
  }
  const links = item.links.filter((link) => link.verdict !== "rejected");
  return (
    <div className="wish">
      <ItemRow item={item} selected={item.id === selectedId} onSelect={onSelect}>
        {item.priority ? <span className={`badge priority-${item.priority}`}>приоритет · {PRIORITIES[item.priority]}</span> : null}
      </ItemRow>
      <div className="wish-links">
        {links.map((link) => (
          <a key={link.id} href={link.url} target="_blank" rel="noopener noreferrer" className="tag tag-accent">
            {link.shop || shopFromUrl(link.url)} · {costText(link)} <Icon name="external" size={14} />
          </a>
        ))}
        <button type="button" className="tag wish-bought" disabled={busy} onClick={bought}
          aria-label={`Купила: ${item.name}`}><Icon name="check" size={14} /> Купила</button>
      </div>
      <ErrorNote>{error}</ErrorNote>
    </div>
  );
}

export default function Wishlist({ items, total, rejected, targets = [], selectedId, onSelect, onAdd, onReset, changed }) {
  const sorted = [...items].sort(wishlistOrder);
  const shown = totalOf(sorted);
  const unpriced = shown.unpriced;
  const [closed, setClosed] = useState({ supplies: true });

  return (
    <>
      <PageTitle action={<button type="button" className="btn btn-fill only-desktop" onClick={() => onAdd({ state: "wishlist" })}><Icon name="plus" size={18} /> В вишлист</button>}>
        Купить
      </PageTitle>
      <SubNav label="Купить" pages={pagesOf("buy")} current="wishlist" />
      <PlanGaps targets={targets} />
      {total === 0 ? (
        <Empty title="Вишлист пока пуст"
          action={<button type="button" className="btn btn-fill" onClick={() => onAdd({ state: "wishlist" })}>Добавить первую вещь</button>}>
          Сюда складывается то, что хочется купить: с приоритетом, ценой и ссылками.
        </Empty>
      ) : (
        <>
          <section className="panel total" aria-label="Суммарная стоимость">
            <div className="label">Суммарная стоимость</div>
            <div className="metric-value accent">{sumText(shown)}</div>
            <div className="metric-note">позиций: {sorted.length}{unpriced ? ` · без цены: ${unpriced}` : ""}</div>
          </section>
          {sorted.length === 0 ? (
            <Empty title="Ничего не нашлось" action={<button type="button" className="btn btn-line" onClick={onReset}>Сбросить фильтры</button>} />
          ) : (
            KINDS.map((kind) => {
              const own = sorted.filter((item) => kind.types.includes(item.type));
              if (!own.length) return null;
              const open = !closed[kind.key];
              return (
                <section key={kind.key} className="wish-kind" aria-label={kind.title}>
                  <button type="button" className="line-btn" aria-expanded={open}
                    onClick={() => setClosed({ ...closed, [kind.key]: open })}>
                    <Icon name={open ? "down" : "right"} size={18} />
                    <span className="grow"><span className="line-name">{kind.title}</span></span>
                    <span className="meta nowrap">{own.length} · {sumText(totalOf(own))}</span>
                  </button>
                  {open ? (
                    <div className="rows">
                      {own.map((item) => <Wish key={item.id} item={item} selectedId={selectedId} onSelect={onSelect} changed={changed} />)}
                    </div>
                  ) : null}
                </section>
              );
            })
          )}
        </>
      )}
      <Rejected items={rejected} onSelect={onSelect} />
    </>
  );
}
