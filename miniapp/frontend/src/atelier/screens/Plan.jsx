import React, { useState } from "react";
import { planSections } from "../logic.js";
import Target from "../Target.jsx";
import TargetForm from "../TargetForm.jsx";
import { Empty, Icon, PageTitle, SectionTitle } from "../ui.jsx";

/** The whole wardrobe plan, met points too, by the parts of the Atelier: add, change, remove a point and count
 *  things towards it. */
export default function Plan({ targets, items, changed, onOpen }) {
  const [form, setForm] = useState(null);                 // {target} to edit, {type} to create
  const sections = planSections(targets);
  const met = targets.filter((t) => t.have >= t.target_qty).length;
  const saved = async () => { setForm(null); await changed(); };
  const add = (type = "clothing") => setForm({ type });

  return (
    <>
      <PageTitle over={targets.length ? `пунктов: ${targets.length} · выполнено: ${met}` : undefined}
        action={<button type="button" className="btn btn-fill" onClick={() => add()}><Icon name="plus" size={18} /> Пункт</button>}>
        План
      </PageTitle>
      {sections.length ? <div className="plan">{sections.map((section) => (
        <section className="panel" key={section.type || "none"}>
          <SectionTitle aside={section.type ? (
            <button type="button" className="icon-btn" aria-label={`Добавить пункт в раздел «${section.label}»`} onClick={() => add(section.type)}>
              <Icon name="plus" size={18} />
            </button>
          ) : null}>
            {section.label}
          </SectionTitle>
          {section.targets.map((target) => (
            <Target key={target.id} target={target} items={items} changed={changed} onOpen={onOpen} onEdit={(t) => setForm({ target: t })} />
          ))}
        </section>
      ))}</div> : (
        <Empty title="План пока пуст" action={<button type="button" className="btn btn-fill" onClick={() => add()}>Добавить первый пункт</button>}>
          Пункт плана — сколько чего нужно: боди, серьги, шампунь. К нему засчитываются вещи из гардероба и вишлиста.
        </Empty>
      )}
      {form ? <TargetForm target={form.target} type={form.type} onClose={() => setForm(null)} onSaved={saved} /> : null}
    </>
  );
}
