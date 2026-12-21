import React, { useState } from "react";
import { groupRoutines, pagesOf } from "../logic.js";
import RoutineForm from "../RoutineForm.jsx";
import { Empty, Icon, PageTitle, SectionTitle, SubNav } from "../ui.jsx";

function Routine({ routine, onOpen, onEdit }) {
  const names = new Map(routine.items.map((i) => [i.id, i.name]));
  const facts = [routine.every_n_days ? `каждые ${routine.every_n_days} дн.` : "", routine.periodicity,
    routine.condition ? `когда: ${routine.condition}` : ""].filter(Boolean);
  return (
    <article className="panel routine">
      <div className="row nowrap">
        <h3 className="line-name grow">{routine.name}</h3>
        <button type="button" className="icon-btn" aria-label={`Править «${routine.name}»`} onClick={() => onEdit(routine)}>
          <Icon name="edit" size={18} />
        </button>
      </div>
      {facts.length ? <div className="meta">{facts.join(" · ")}</div> : null}
      <ol className="steps">
        {routine.steps.map((step, index) => (
          <li key={`${step.order}-${index}`}>
            <span>{step.text}</span>
            {names.has(step.item_id)
              ? <button type="button" className="tag tag-accent" onClick={() => onOpen(step.item_id)}>{names.get(step.item_id)}</button>
              : null}
          </li>
        ))}
      </ol>
      {routine.notes ? <p className="prewrap">{routine.notes}</p> : null}
    </article>
  );
}

/** Routines from the import or made here; each is changed or removed from its editor. */
export default function Routines({ routines, items, changed, onOpen }) {
  const [form, setForm] = useState(null);                 // {routine} to edit, {} to create
  const saved = async () => { setForm(null); await changed(); };
  const edit = (routine) => setForm({ routine });
  return (
    <>
      <PageTitle action={<button type="button" className="btn btn-fill" onClick={() => setForm({})}><Icon name="plus" size={18} /> Рутина</button>}>
        Рутины
      </PageTitle>
      <SubNav label="Я" pages={pagesOf("me")} current="routines" />
      <p className="lead">Когда что делать по дням недели, видно в разделе «Сегодня»: раз в неделю выпадает на воскресенье, раз в месяц на первое воскресенье месяца.</p>
      {routines.length === 0 ? (
        <Empty title="Рутин пока нет" action={<button type="button" className="btn btn-fill" onClick={() => setForm({})}>Добавить рутину</button>}>
          Запиши первую рутину здесь.
        </Empty>
      ) : groupRoutines(routines).map((group) => (
        <section className="routine-group" key={group.kind || "none"}>
          <SectionTitle>{group.title}</SectionTitle>
          <div className="coverage">
            {group.routines.map((routine) => <Routine key={routine.id} routine={routine} onOpen={onOpen} onEdit={edit} />)}
          </div>
        </section>
      ))}
      {form ? <RoutineForm routine={form.routine} items={items} onClose={() => setForm(null)} onSaved={saved} /> : null}
    </>
  );
}
