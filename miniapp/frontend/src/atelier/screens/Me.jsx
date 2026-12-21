import React from "react";
import { PROFILE, plural, sumText } from "../logic.js";
import { Icon, PageTitle } from "../ui.jsx";

function Row({ href, title, sub }) {
  return (
    <a className="hub-row" href={href}>
      <span className="grow min0">
        <span className="hub-title">{title}</span>
        {sub ? <span className="line-sub">{sub}</span> : null}
      </span>
      <Icon name="right" size={20} />
    </a>
  );
}

/** Everything about her rather than about one thing: profile, routines, numbers, guides. */
export default function Me({ data }) {
  const filled = data.profile.filter((p) => p.content || p.entries?.length).length;
  const routines = data.routines.length;
  const { owned } = data.summary;
  return (
    <>
      <PageTitle over="Kai Lark">Я</PageTitle>
      <div className="hub">
        <Row href="#/profile" title="Профиль"
          sub={`${Object.values(PROFILE).join(", ").toLowerCase()}${filled ? "" : " · пока не заполнено"}`} />
        <Row href="#/measurements" title="Мерки"
          sub={data.measurements.length ? `журнал замеров: ${data.measurements.length}` : "пока нет замеров"} />
        <Row href="#/routines" title="Рутины ухода"
          sub={routines ? `${routines} ${plural(routines, "рутина", "рутины", "рутин")}: что и когда делать` : "пока нет"} />
        <Row href="#/summary" title="Сводка" sub={`стоимость гардероба ${sumText(owned)}, палитра, что заканчивается`} />
        <Row href="#/items" title="Продаю, память, архив" sub="в гардеробе, по статусам над списком" />
        <Row href="#/guides" title="Гайды и мастера" sub="советы по уходу и вещам, мастера и салоны" />
      </div>
    </>
  );
}
