import React, { useState } from "react";
import { api } from "../api.js";
import { buyQueue, priorityText, today, careQueue, costText, shopFromUrl, shortageText, splitPlan, sumText, targetLabel, totalOf, wishGroups, wishlistOrder } from "../logic.js";
import Target, { DoneTarget } from "../Target.jsx";
import TargetForm from "../TargetForm.jsx";
import { Empty, ErrorNote, Icon, PageTitle, SectionTitle } from "../ui.jsx";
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

/** A plan point with what waits for it: how many are missing, and its counting and note one tap away. */
function PlanGroup({ group, allItems, selectedId, onSelect, changed, onEdit }) {
  const [open, setOpen] = useState(false);
  const { target, wishes } = group;
  return (
    <div className="plan-group">
      <div className="plan-group-head">
        <button type="button" className="line-btn grow" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name={open ? "down" : "right"} size={18} />
          <span className="grow min0 line-name">{targetLabel(target)}</span>
          <span className="badge nowrap">{shortageText(target)}</span>
        </button>
        <button type="button" className="icon-btn" aria-label={`Править пункт «${targetLabel(target)}»`} onClick={() => onEdit(target)}>
          <Icon name="edit" size={18} />
        </button>
      </div>
      {open ? <Target target={target} items={allItems} changed={changed} onOpen={onSelect} /> : null}
      {wishes.map((item) => <Wish key={item.id} item={item} selectedId={selectedId} onSelect={onSelect} changed={changed} />)}
      {!wishes.length ? <p className="muted">В вишлисте под этот пункт пока ничего.</p> : null}
    </div>
  );
}

/** One wished thing: its row, its shops, and «Купила», which moves it to the things she has (dated today). */
function Wish({ item, selectedId, onSelect, changed }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function bought() {
    setBusy(true); setError("");
    // a wish becomes hers; a thing of hers that ran out is in stock again
    // a new pack is opened today: its uses count from here
    const body = item.state === "owned" ? { availability: "in_stock", opened_on: today() } : { state: "owned" };
    try { await api(`/items/${item.id}`, { method: "PATCH", body }); await changed(); }
    catch (err) { setError(err.message); setBusy(false); }
  }
  const links = (item.links || []).filter((link) => link.verdict !== "rejected");
  return (
    <div className="wish">
      <ItemRow item={item} selected={item.id === selectedId} onSelect={onSelect}>
        {item.state === "wishlist" && item.priority ? <span className={`badge priority-${item.priority}`}>{priorityText(item)}</span> : null}
      </ItemRow>
      <div className="wish-links">
        {links.map((link) => (
          <a key={link.id} href={link.url} target="_blank" rel="noopener noreferrer" className="tag tag-accent">
            {link.shop || shopFromUrl(link.url)} · {costText(link)} <Icon name="external" size={14} />
          </a>
        ))}
        <button type="button" className="tag wish-bought" disabled={busy} onClick={bought}
          aria-label={`Купила: ${item.name}`}><Icon name="check" size={14} /> {item.state === "owned" ? "Купила снова" : "Купила"}</button>
      </div>
      <ErrorNote>{error}</ErrorNote>
    </div>
  );
}

/** «Купить»: the wishlist laid out by the plan. Each unmet plan point with the wishes it waits for, then the wishes
 *  outside the plan; care and supplies apart; met points folded; things decided against at the end. */
export default function Wishlist({ items, total, rejected, targets = [], allItems = [], filtered = false, selectedId, onSelect, onAdd, onReset, changed }) {
  const sorted = [...items].sort(wishlistOrder);
  const shown = totalOf(sorted);
  const unpriced = shown.unpriced;
  const [closed, setClosed] = useState({ supplies: true });
  const [doneOpen, setDoneOpen] = useState(false);
  const [form, setForm] = useState(null);                 // {target} to edit, {type} to create
  const { done } = splitPlan(targets);
  const saved = async () => { setForm(null); await changed(); };
  const edit = (target) => setForm({ target });
  const actions = (
    <span className="row nowrap">
      <button type="button" className="btn btn-line" onClick={() => setForm({ type: "clothing" })}><Icon name="plus" size={18} /> Пункт плана</button>
      <button type="button" className="btn btn-fill only-desktop" onClick={() => onAdd({ state: "wishlist" })}><Icon name="plus" size={18} /> В вишлист</button>
    </span>
  );

  return (
    <>
      <PageTitle over={sorted.length ? `${sorted.length} в вишлисте · ${sumText(shown)}${unpriced ? ` · без цены: ${unpriced}` : ""}` : undefined} action={actions}>
        Купить
      </PageTitle>
      {total === 0 && !targets.length ? (
        <Empty title="Пока нечего покупать"
          action={<button type="button" className="btn btn-fill" onClick={() => onAdd({ state: "wishlist" })}>Добавить первую вещь</button>}>
          Сюда складывается то, что хочется купить, по пунктам плана: сколько чего нужно и что под это присмотрено.
        </Empty>
      ) : (
        <>
          {sorted.length === 0 && filtered ? (
            <Empty title="Ничего не нашлось" action={<button type="button" className="btn btn-line" onClick={onReset}>Сбросить фильтры</button>} />
          ) : (
            <>
            {[...buyQueue(sorted), ...careQueue(sorted, allItems).map((t) => ({ ...t, key: `care-${t.key}`, title: `Уход · ${t.title}` }))].map((tier) => (
              <section key={tier.key} className="panel buy-queue" aria-label={tier.title}>
                <SectionTitle aside={<span className="meta nowrap">{tier.wishes.length} · {sumText(totalOf(tier.wishes))}</span>}>{tier.title}</SectionTitle>
                <div className="rows">
                  {tier.wishes.map((item) => <Wish key={item.id} item={item} selectedId={selectedId} onSelect={onSelect} changed={changed} />)}
                </div>
              </section>
            ))}
            {buyQueue(sorted).length || careQueue(sorted, allItems).length ? <p className="meta">Остальное может подождать: ниже всё по плану.</p> : null}
            {KINDS.map((kind) => {
              const own = sorted.filter((item) => kind.types.includes(item.type));
              const plan = targets.filter((t) => kind.types.includes(t.type) || (kind.key === "capsule" && !t.type));
              const { groups, rest } = wishGroups(own, plan, { filtered });
              if (!own.length && !groups.length) return null;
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
                      {groups.map((group) => (
                        <PlanGroup key={group.target.id} group={group} allItems={allItems} selectedId={selectedId} onSelect={onSelect}
                          changed={changed} onEdit={edit} />
                      ))}
                      {rest.length ? (
                        <div className="plan-group">
                          {groups.length ? <div className="label sub-label">Вне плана</div> : null}
                          {rest.map((item) => <Wish key={item.id} item={item} selectedId={selectedId} onSelect={onSelect} changed={changed} />)}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </section>
              );
            })}
            </>
          )}
          {done.length ? (
            <section className="wish-kind" aria-label="Закрыто по плану">
              <button type="button" className="line-btn" aria-expanded={doneOpen} onClick={() => setDoneOpen(!doneOpen)}>
                <Icon name={doneOpen ? "down" : "right"} size={18} />
                <span className="grow line-name">Закрыто по плану</span>
                <span className="meta">{done.length}</span>
              </button>
              {doneOpen ? done.map((target) => (
                <DoneTarget key={target.id} target={target} items={allItems} changed={changed} onOpen={onSelect} onEdit={edit} />
              )) : null}
            </section>
          ) : null}
        </>
      )}
      <Rejected items={rejected} onSelect={onSelect} />
      {form ? <TargetForm target={form.target} type={form.type} onClose={() => setForm(null)} onSaved={saved} /> : null}
    </>
  );
}
