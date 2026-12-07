import React from "react";
import { TRUST, groupRoutines } from "../logic.js";
import { Empty, PageTitle, SectionTitle } from "../ui.jsx";
import { LookTabs } from "./Looks.jsx";

function Routine({ routine, onOpen }) {
  const names = new Map(routine.items.map((i) => [i.id, i.name]));
  const facts = [routine.every_n_days ? `каждые ${routine.every_n_days} дн.` : "", routine.periodicity,
    routine.condition ? `когда: ${routine.condition}` : ""].filter(Boolean);
  return (
    <article className="panel routine">
      <h3 className="line-name">{routine.name}</h3>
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
      {routine.trust !== "stated" ? <span className="badge">{TRUST[routine.trust]}</span> : null}
    </article>
  );
}

/** Read only: routines come from the import. */
export default function Routines({ routines, onOpen }) {
  return (
    <>
      <PageTitle>Рутины</PageTitle>
      <LookTabs current="routines" />
      {routines.length === 0 ? (
        <Empty title="Рутин пока нет">Они появятся после импорта: открой «Импорт», проверь черновики и запиши их.</Empty>
      ) : groupRoutines(routines).map((group) => (
        <section className="routine-group" key={group.kind || "none"}>
          <SectionTitle>{group.title}</SectionTitle>
          <div className="coverage">
            {group.routines.map((routine) => <Routine key={routine.id} routine={routine} onOpen={onOpen} />)}
          </div>
        </section>
      ))}
    </>
  );
}
