import React, { useEffect, useMemo, useState } from "react";
import { api, weatherNow } from "../api.js";
import {
  OCCASIONS, WEATHERS, careDay, careWeek, fittingLooks, lookLines, offCalendar, randomLookNote, randomLookQuery, seasonOf,
  today, weatherCode,
} from "../logic.js";
import LookCost from "../LookCost.jsx";
import { ErrorNote, Icon, PageTitle, SectionTitle, Thumb } from "../ui.jsx";

function storage() {
  try { return window.localStorage; } catch { return null; }
}
const doneKey = (iso) => `atelier-care-${iso}`;
function readDone(iso) {
  try { return JSON.parse(storage()?.getItem(doneKey(iso)) || "{}"); } catch { return {}; }
}

/** «Карго хаки» or «Карго хаки вместо …» with the swap button; a thing with no stand-in is marked as missing. */
function Line({ line, onSwap, onOpen }) {
  const item = line.shown || line.original;
  return (
    <li className="slot-line">
      {item ? <Thumb item={item} size={36} photoSize={44} /> : <span className="dot dot-unknown" style={{ width: 36, height: 36 }} aria-hidden="true" />}
      <button type="button" className="slot-name" onClick={() => item && onOpen(item.id)} disabled={!item}>
        {line.slot ? <span className="label">{line.slot}</span> : null}
        <span className="line-name">{item ? item.name : line.text || "вещь из образа"}</span>
        {line.swapped ? <span className="meta">вместо: {line.original.name}</span> : null}
      </button>
      {line.missing ? <span className="badge badge-out">нет</span> : null}
      {line.options.length > 1 ? (
        <button type="button" className="icon-btn swap" onClick={onSwap} aria-label={`Другая вещь${line.slot ? `: ${line.slot}` : ""}`}>
          <Icon name="swap" size={18} />
        </button>
      ) : null}
    </li>
  );
}

/** The look for today: by season and the weather where she is, any owned thing of the same slot can replace one. */
function TodayLook({ looks, items, weather, changed, onOpen }) {
  const code = weatherCode(weather);
  const [scenario, setScenario] = useState("");
  const [state, setState] = useState({ look: null, note: "", fallback: false, weatherKept: Boolean(code) });
  const [picks, setPicks] = useState({});
  const [worn, setWorn] = useState(false);
  const [error, setError] = useState("");

  async function pick(nextScenario = scenario) {
    setError(""); setWorn(false); setPicks({});
    const season = seasonOf();
    try {
      let result = await api(`/looks/random${randomLookQuery({ scenario: nextScenario, season, weather: code, gap: 7 })}`);
      let weatherKept = Boolean(code);
      if (!result.look && code) {
        result = await api(`/looks/random${randomLookQuery({ scenario: nextScenario, season, gap: 7 })}`);
        weatherKept = false;
      }
      if (result.look) { setState({ look: result.look, note: randomLookNote(result), fallback: false, weatherKept }); return; }
      // every look that fits needs something to buy: take one anyway, its missing things are replaced from the wardrobe
      const pool = fittingLooks(looks, { season, weather: code });
      const chosen = pool.length ? pool[Math.floor(Math.random() * pool.length)] : null;
      setState({ look: chosen, note: chosen ? "Чего нет, заменила похожим из твоего." : randomLookNote(result), fallback: true, weatherKept: false });
    } catch (err) { setError(err.message); }
  }
  useEffect(() => { if (looks.length) pick(); }, [code, looks.length]);   // eslint-disable-line react-hooks/exhaustive-deps

  const lines = useMemo(() => (state.look ? lookLines(state.look, items, picks) : []), [state.look, items, picks]);
  const shownIds = [...new Set(lines.filter((l) => l.shown).map((l) => l.shown.id))];
  const swapped = state.fallback || lines.some((l) => l.swapped);

  async function wear() {
    setError("");
    try {
      if (!swapped) await api(`/looks/${state.look.id}/wears`, { method: "POST", body: { worn_on: today() } });
      else for (const id of shownIds) await api(`/items/${id}/wears`, { method: "POST", body: { worn_on: today() } });
      setWorn(true); await changed();
    } catch (err) { setError(err.message); }
  }

  if (!looks.length) {
    return (
      <section className="today-block" aria-label="Что надеть">
        <SectionTitle>Что надеть</SectionTitle>
        <p className="muted">Образов пока нет. <a className="accent" href="#/looks">Собери первый</a> из своих вещей.</p>
      </section>
    );
  }
  return (
    <section className="today-block" aria-label="Что надеть">
      <SectionTitle aside={code ? <span className="meta">{state.weatherKept ? `по погоде: ${WEATHERS[code]}` : "под погоду образа нет"}</span> : null}>Что надеть</SectionTitle>
      <div className="chips scroll-x" role="group" aria-label="Повод, если нужен">
        {OCCASIONS.map((word) => (
          <button type="button" key={word} className="chip" aria-pressed={scenario === word}
            onClick={() => { const next = scenario === word ? "" : word; setScenario(next); pick(next); }}>{word}</button>
        ))}
      </div>
      {state.look ? (
        <div className="panel look-today">
          <div className="look-today-head">
            <span className="line-name">{state.look.title}</span>
            {state.note ? <span className="meta">{state.note}</span> : null}
          </div>
          <ol className="slot-lines">
            {lines.map((line) => (
              <Line key={line.key} line={line} onOpen={onOpen}
                onSwap={() => { setWorn(false); setPicks({ ...picks, [line.key]: (picks[line.key] || 0) + 1 }); }} />
            ))}
          </ol>
          <LookCost ids={shownIds} />
          <div className="row nowrap">
            <button type="button" className="btn btn-fill grow" disabled={worn || !shownIds.length} onClick={wear}>{worn ? "Отмечено: надела" : "Надела"}</button>
            <button type="button" className="btn btn-line" onClick={() => pick()}>Другой</button>
          </div>
        </div>
      ) : <p className="muted">{state.note || "Подбираю…"}</p>}
      <ErrorNote>{error}</ErrorNote>
    </section>
  );
}

function Steps({ routine, done, toggle }) {
  return (
    <div className="care-routine">
      <div className="meta">{routine.name}</div>
      <ul className="care-steps">
        {routine.steps.map((step, index) => {
          const key = `${routine.id}-${index}`;
          return (
            <li key={key}>
              <button type="button" className="care-step" aria-pressed={Boolean(done[key])} onClick={() => toggle(key)}>
                <span className="care-box" aria-hidden="true">{done[key] ? <Icon name="check" size={16} /> : null}</span>
                <span>{step.text}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Care of the day from the routines' schedules, with a week ahead; ticks are kept on this device for the day. */
function Care({ routines }) {
  const now = today();
  const [day, setDay] = useState(now);
  const [done, setDone] = useState(() => readDone(now));
  useEffect(() => { setDone(readDone(day)); }, [day]);
  const toggle = (key) => {
    const next = { ...done, [key]: !done[key] };
    setDone(next);
    try { storage()?.setItem(doneKey(day), JSON.stringify(next)); } catch { /* private mode: ticks live until reload */ }
  };
  if (!routines.length) {
    return (
      <section className="today-block" aria-label="Уход">
        <SectionTitle>Уход</SectionTitle>
        <p className="muted">Рутин пока нет. <a className="accent" href="#/routines">Добавь первую</a>.</p>
      </section>
    );
  }
  const parts = careDay(routines, day);
  const week = careWeek(routines, now);
  const rare = offCalendar(routines);
  return (
    <section className="today-block" aria-label="Уход">
      <SectionTitle aside={<a className="meta" href="#/routines">рутины</a>}>Уход</SectionTitle>
      <div className="week" role="group" aria-label="Неделя ухода">
        {week.map((d) => (
          <button type="button" key={d.date} className="week-day" aria-pressed={d.date === day} onClick={() => setDay(d.date)}>
            <span className="label">{d.weekday}</span>
            <span className="week-num">{d.day}</span>
            <span className="week-dots" aria-hidden="true">{d.routines.map((r) => <span key={r.id} />)}</span>
            <span className="sr-only">{d.routines.length ? d.routines.map((r) => r.name).join(", ") : "только ежедневное"}</span>
          </button>
        ))}
      </div>
      {parts.map((group) => (
        <div className="care-part" key={group.part}>
          <div className="label accent">{group.part}</div>
          {group.routines.map((routine) => <Steps key={routine.id} routine={routine} done={done} toggle={toggle} />)}
        </div>
      ))}
      {rare.length ? <p className="meta">Реже, по своему графику: {rare.map((r) => r.name).join(", ")}.</p> : null}
    </section>
  );
}

/** The first open plan point with what waits for it in the wishlist. */
function NextBuy({ targets }) {
  const open = targets.filter((t) => t.have < t.target_qty);
  const first = open.find((t) => t.buy?.length) || open[0];
  if (!first) return null;
  const name = first.spec ? `${first.category}: ${first.spec}` : first.category;
  return (
    <a className="next-buy" href="#/wishlist">
      <span className="grow min0">
        <span className="label accent">купить следующим</span>
        <span className="line-name">{first.buy?.[0]?.name || name}</span>
        <span className="line-sub">{first.category}: есть {first.have} из {first.target_qty}</span>
      </span>
      <Icon name="right" size={20} />
    </a>
  );
}

export default function Today({ data, changed, onOpen }) {
  const [weather, setWeather] = useState(undefined);       // undefined while asking, null when unknown
  useEffect(() => { let alive = true; weatherNow().then((w) => { if (alive) setWeather(w); }); return () => { alive = false; }; }, []);
  const date = new Intl.DateTimeFormat("ru-RU", { weekday: "short", day: "numeric", month: "long" }).format(new Date());
  const over = [date.replace(",", " ·"), weather ? `${weather.temp > 0 ? "+" : ""}${Math.round(weather.temp)}° · ${weather.city}` : ""]
    .filter(Boolean).join(" · ");
  const owned = data.items.filter((i) => i.state === "owned");
  return (
    <>
      <PageTitle over={over}>Сегодня</PageTitle>
      {weather === undefined ? <p className="muted" role="status">Смотрю погоду…</p>
        : <TodayLook looks={data.looks} items={owned} weather={weather} changed={changed} onOpen={onOpen} />}
      <Care routines={data.routines} />
      <NextBuy targets={data.summary.targets || []} />
    </>
  );
}
