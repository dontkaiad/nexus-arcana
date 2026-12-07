import React, { useState } from "react";
import { PRIORITIES, money, priceOf, shopFromUrl } from "../logic.js";
import { Empty, Icon, PageTitle } from "../ui.jsx";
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

export default function Wishlist({ items, total, rejected, selectedId, onSelect, onAdd, onReset }) {
  const sorted = [...items].sort((a, b) => (a.priority || 9) - (b.priority || 9) || b.id - a.id);
  const priced = sorted.map(priceOf).filter((p) => p !== null);
  const sum = priced.reduce((acc, p) => acc + p, 0);
  const unpriced = sorted.length - priced.length;

  return (
    <>
      <PageTitle action={<button type="button" className="btn btn-fill only-desktop" onClick={() => onAdd({ state: "wishlist" })}><Icon name="plus" size={18} /> В вишлист</button>}>
        Вишлист
      </PageTitle>
      {total === 0 ? (
        <Empty title="Вишлист пока пуст"
          action={<button type="button" className="btn btn-fill" onClick={() => onAdd({ state: "wishlist" })}>Добавить первую вещь</button>}>
          Сюда складывается то, что хочется купить: с приоритетом, ценой и ссылками.
        </Empty>
      ) : (
        <>
          <section className="panel total" aria-label="Суммарная стоимость">
            <div className="label">Суммарная стоимость</div>
            <div className="metric-value accent">{money(sum)}</div>
            <div className="metric-note">позиций: {sorted.length}{unpriced ? ` · без цены: ${unpriced}` : ""}</div>
          </section>
          {sorted.length === 0 ? (
            <Empty title="Ничего не нашлось" action={<button type="button" className="btn btn-line" onClick={onReset}>Сбросить фильтры</button>} />
          ) : (
            <div className="rows">
              {sorted.map((item) => (
                <div className="wish" key={item.id}>
                  <ItemRow item={item} selected={item.id === selectedId} onSelect={onSelect}>
                    {item.priority ? <span className={`badge priority-${item.priority}`}>приоритет · {PRIORITIES[item.priority]}</span> : null}
                  </ItemRow>
                  {item.links.some((link) => link.verdict !== "rejected") ? (
                    <div className="wish-links">
                      {item.links.filter((link) => link.verdict !== "rejected").map((link) => (
                        <a key={link.id} href={link.url} target="_blank" rel="noopener noreferrer" className="tag tag-accent">
                          {link.shop || shopFromUrl(link.url)} · {money(link.price)} <Icon name="external" size={14} />
                        </a>
                      ))}
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          )}
        </>
      )}
      <Rejected items={rejected} onSelect={onSelect} />
    </>
  );
}
