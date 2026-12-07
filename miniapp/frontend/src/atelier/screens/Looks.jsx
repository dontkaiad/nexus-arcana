import React, { useState } from "react";
import { SEASONS, STATES, TRUST, money, plural } from "../logic.js";
import { Dot, Empty, Icon, PageTitle } from "../ui.jsx";

function Entry({ entry, onOpen }) {
  const { item } = entry;
  const number = entry.purchase_no ?? item?.purchase_no;
  if (!item) {
    return (
      <li className="entry">
        <Dot color="" size={22} />
        <span className="grow min0">
          <span className="line-name">{entry.free_text || `Покупка № ${entry.purchase_no}`}</span>
          {number ? <span className="meta">{entry.free_text ? `№ ${number} · ` : ""}такой вещи пока нет</span> : null}
        </span>
      </li>
    );
  }
  return (
    <li>
      <button type="button" className="entry entry-btn" onClick={() => onOpen(item.id)}>
        <Dot color={item.color} size={22} />
        <span className="grow min0">
          <span className="line-name">{item.name}</span>
          <span className="meta">{[number ? `№ ${number}` : "", STATES[item.state], entry.free_text].filter(Boolean).join(" · ")}</span>
        </span>
        <span className="price">{money(item.price)}</span>
      </button>
    </li>
  );
}

/** Phone only: the sidebar of a wide screen lists both. */
export function LookTabs({ current }) {
  return (
    <nav className="segments only-narrow" aria-label="Образы и рутины">
      <a href="#/looks" aria-current={current === "looks" ? "page" : undefined}>Образы</a>
      <a href="#/routines" aria-current={current === "routines" ? "page" : undefined}>Рутины</a>
    </nav>
  );
}

/** Outfit formulas, read only: they come from the import. */
export default function Looks({ looks, onOpen }) {
  const [open, setOpen] = useState(null);
  return (
    <>
      <PageTitle>Образы</PageTitle>
      <LookTabs current="looks" />
      {looks.length === 0 ? (
        <Empty title="Образов пока нет">Формулы появятся после импорта: открой «Импорт», проверь черновики и запиши их.</Empty>
      ) : (
        <div className="look-list">
          {looks.map((look) => {
            const missing = look.entries.filter((e) => !["owned", "rejected"].includes(e.item?.state) && (e.item || e.purchase_no)).length;
            const facts = [look.scenario, look.seasons.map((s) => SEASONS[s]).join(", "), look.weather].filter(Boolean);
            return (
              <article className="panel look" key={look.id}>
                <button type="button" className="line-btn" aria-expanded={open === look.id} onClick={() => setOpen(open === look.id ? null : look.id)}>
                  <Icon name={open === look.id ? "down" : "right"} size={18} />
                  <span className="grow min0">
                    <span className="line-name">{look.title}</span>
                    {facts.length ? <span className="line-sub">{facts.join(" · ")}</span> : null}
                  </span>
                  {missing ? <span className="badge">купить: {missing}</span> : null}
                  <span className="meta nowrap">{look.entries.length} {plural(look.entries.length, "вещь", "вещи", "вещей")}</span>
                </button>
                {open === look.id ? (
                  <>
                    <ol className="entries">
                      {look.entries.map((entry) => <Entry key={entry.position} entry={entry} onOpen={onOpen} />)}
                    </ol>
                    {look.notes ? <p className="prewrap">{look.notes}</p> : null}
                    {look.trust !== "stated" ? <span className="badge">{TRUST[look.trust]}</span> : null}
                  </>
                ) : null}
              </article>
            );
          })}
        </div>
      )}
    </>
  );
}
