import React, { useState } from "react";
import { pagesOf, planSections, shortageText, splitPlan, targetLabel } from "../logic.js";
import Target from "../Target.jsx";
import TargetForm from "../TargetForm.jsx";
import { Empty, Icon, PageTitle, SectionTitle, SubNav } from "../ui.jsx";

/** A met point as one line; a tap opens it in full, to change it or the things counted towards it. */
function DoneTarget({ target, items, changed, onOpen, onEdit }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="done-target">
      <button type="button" className="line-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name={open ? "down" : "right"} size={18} />
        <span className="grow min0 line-name">{targetLabel(target)}</span>
        <span className="meta nowrap">{shortageText(target)}</span>
      </button>
      {open ? <Target target={target} items={items} changed={changed} onOpen={onOpen} onEdit={onEdit} /> : null}
    </div>
  );
}

/** The wardrobe plan: what is still missing first, by the parts of the Atelier; met points folded into one line.
 *  Add, change, remove a point and count things towards it. */
export default function Plan({ targets, items, changed, onOpen }) {
  const [form, setForm] = useState(null);                 // {target} to edit, {type} to create
  const [doneOpen, setDoneOpen] = useState(false);
  const { open, done } = splitPlan(targets);
  const sections = planSections(open);
  const saved = async () => { setForm(null); await changed(); };
  const add = (type = "clothing") => setForm({ type });
  const edit = (target) => setForm({ target });

  return (
    <>
      <PageTitle over={targets.length ? `не хватает: ${open.length} · закрыто: ${done.length}` : undefined}
        action={<button type="button" className="btn btn-fill" onClick={() => add()}><Icon name="plus" size={18} /> Пункт</button>}>
        Купить
      </PageTitle>
      <SubNav label="Купить" pages={pagesOf("buy")} current="plan" />
      {targets.length ? (
        <div className="plan">
          {sections.map((section) => (
            <section className="panel" key={section.type || "none"}>
              <SectionTitle aside={section.type ? (
                <button type="button" className="icon-btn" aria-label={`Добавить пункт в раздел «${section.label}»`} onClick={() => add(section.type)}>
                  <Icon name="plus" size={18} />
                </button>
              ) : null}>
                {section.label}
              </SectionTitle>
              {section.targets.map((target) => (
                <Target key={target.id} target={target} items={items} changed={changed} onOpen={onOpen} onEdit={edit} />
              ))}
            </section>
          ))}
          {!open.length ? <p className="muted">По плану всё есть.</p> : null}
          {done.length ? (
            <section className="panel" aria-label="Закрытые пункты">
              <button type="button" className="line-btn" aria-expanded={doneOpen} onClick={() => setDoneOpen(!doneOpen)}>
                <Icon name={doneOpen ? "down" : "right"} size={18} />
                <span className="grow line-name">Закрыто: {done.length}</span>
              </button>
              {doneOpen ? done.map((target) => (
                <DoneTarget key={target.id} target={target} items={items} changed={changed} onOpen={onOpen} onEdit={edit} />
              )) : null}
            </section>
          ) : null}
        </div>
      ) : (
        <Empty title="План пока пуст" action={<button type="button" className="btn btn-fill" onClick={() => add()}>Добавить первый пункт</button>}>
          Пункт плана — сколько чего нужно: боди, серьги, шампунь. К нему засчитываются вещи из гардероба и вишлиста.
        </Empty>
      )}
      {form ? <TargetForm target={form.target} type={form.type} onClose={() => setForm(null)} onSaved={saved} /> : null}
    </>
  );
}
