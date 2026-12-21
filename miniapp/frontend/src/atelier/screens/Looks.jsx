import React, { useState } from "react";
import { api } from "../api.js";
import { STATES, costText, itemHex, lookGaps, pagesOf, plural, seasonsText } from "../logic.js";
import LookCost from "../LookCost.jsx";
import LookForm from "../LookForm.jsx";
import { Dot, Empty, Icon, PageTitle, SubNav, Thumb } from "../ui.jsx";
import Unfilled from "../Unfilled.jsx";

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
        <Dot hex={itemHex(item)} size={22} />
        <span className="grow min0">
          <span className="line-name">{item.name}</span>
          <span className="meta">{[number ? `№ ${number}` : "", STATES[item.state], entry.free_text].filter(Boolean).join(" · ")}</span>
        </span>
        <span className="price">{costText(item)}</span>
      </button>
    </li>
  );
}

/** Outfit formulas, from the import or made here; a look is changed or removed from its editor. */
export default function Looks({ looks, items, changed, onOpen }) {
  const [open, setOpen] = useState(null);
  const [form, setForm] = useState(null);                 // {look} to edit, {} to create
  const saved = async () => { setForm(null); await changed(); };
  const addButton = <button type="button" className="btn btn-fill" onClick={() => setForm({})}><Icon name="plus" size={18} /> Образ</button>;
  return (
    <>
      <PageTitle action={addButton}>Гардероб</PageTitle>
      <SubNav label="Гардероб" pages={pagesOf("wardrobe")} current="looks" />
      <p className="lead">Образ это формула из вещей. Подобрать на сегодня и заменить вещь похожей можно в разделе «Сегодня».</p>
      {looks.length === 0 ? (
        <Empty title="Образов пока нет" action={<button type="button" className="btn btn-fill" onClick={() => setForm({})}>Добавить образ</button>}>
          Собери образ из своих вещей здесь.
        </Empty>
      ) : (
        <div className="look-list">
          {looks.map((look) => {
            const missing = look.entries.filter((e) => !["owned", "rejected"].includes(e.item?.state) && (e.item || e.purchase_no)).length;
            const scenario = look.scenario && look.scenario.trim() !== look.title.trim() ? look.scenario : "";
            const facts = [scenario, seasonsText(look.seasons), look.weather].filter(Boolean);
            const pictured = look.entries.filter((e) => e.item);
            const save = async (body) => { await api(`/looks/${look.id}`, { method: "PATCH", body }); await changed(); };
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
                {pictured.length ? (
                  <div className="look-strip" aria-hidden="true">
                    {pictured.map((e) => <Thumb key={e.position} item={e.item} size={44} photoSize={56} />)}
                  </div>
                ) : null}
                <LookCost ids={[...new Set(look.entries.filter((e) => e.item?.state === "owned").map((e) => e.item.id))]} />
                {open === look.id ? (
                  <>
                    <ol className="entries">
                      {look.entries.map((entry) => <Entry key={entry.position} entry={entry} onOpen={onOpen} />)}
                    </ol>
                    {look.notes ? <p className="prewrap">{look.notes}</p> : null}
                    <button type="button" className="btn btn-quiet" onClick={() => setForm({ look })}><Icon name="edit" size={16} /> Править</button>
                    <Unfilled fields={lookGaps(look)} save={save} />
                  </>
                ) : null}
              </article>
            );
          })}
        </div>
      )}
      {form ? <LookForm look={form.look} items={items} onClose={() => setForm(null)} onSaved={saved} /> : null}
    </>
  );
}
