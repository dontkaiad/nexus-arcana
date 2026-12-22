import React, { useEffect, useMemo, useState } from "react";
import { api, todayNow } from "../api.js";
import {
  OCCASIONS, WEATHERS, WEEKDAYS, addDays, careDay, careTally, careWeek, periodOn, periodRoutine, situational, weekdayOf, fittingLooks, lookLines, nextBuy, offCalendar, randomLookNote, randomLookQuery, seasonOf,
  today, WEATHER_RULES, WET_RULES, weatherCode, weatherRule,
} from "../logic.js";
import LookCost from "../LookCost.jsx";
import { ErrorNote, Icon, PageTitle, SectionTitle, Thumb } from "../ui.jsx";


/** «Карго хаки» or «Карго хаки вместо …» with the swap button; a thing with no stand-in is marked as missing. */
function Line({ line, onSwap, onOpen }) {
  const item = line.shown || line.original;
  return (
    <li className="slot-line">
      {item ? <Thumb item={item} size={36} photoSize={44} /> : <span className="dot dot-unknown" style={{ width: 36, height: 36 }} aria-hidden="true" />}
      <button type="button" className="slot-name" onClick={() => item && onOpen(item.id)} disabled={!item}>
        {line.slot ? <span className="label">{line.slot}</span> : null}
        <span className="line-name">{item ? item.name : line.text || "вещь из образа"}</span>
        {line.swapped ? <span className="meta">вместо: {line.original.name}{line.wetNote ? " — мокнет" : line.weatherNote ? " — по погоде" : ""}</span> : null}
        {line.added ? <span className="meta">по погоде</span> : null}
        {!line.swapped && line.merged ? (
          <span className="meta">или: {[line.original, ...line.alternatives].filter((o) => o.id !== item?.id).map((o) => o.name).join(", ")}</span>
        ) : null}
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
function TodayLook({ looks, items, weather, day, changed, onOpen }) {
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
      const temp = typeof weather?.temp === "number" ? weather.temp : null;
      let result = await api(`/looks/random${randomLookQuery({ scenario: nextScenario, season, weather: code, gap: 7, temp })}`);
      let weatherKept = Boolean(code);
      if (!result.look && code) {
        result = await api(`/looks/random${randomLookQuery({ scenario: nextScenario, season, gap: 7 })}`);
        weatherKept = false;
      }
      if (result.look) { setState({ look: result.look, note: randomLookNote(result), fallback: false, weatherKept }); return; }
      // every look that fits needs something to buy: take one anyway, its missing things are replaced from the wardrobe
      const pool = fittingLooks(looks, { season, weather: code, scenario: nextScenario, temp });
      const chosen = pool.length ? pool[Math.floor(Math.random() * pool.length)] : null;
      const none = nextScenario ? `Образа с поводом «${nextScenario}» нет. Добавь его в разделе «Гардероб» → «Образы».` : randomLookNote(result);
      setState({ look: chosen, note: chosen ? "Чего нет, заменила похожим из твоего." : none, fallback: true, weatherKept: false });
    } catch (err) { setError(err.message); }
  }
  useEffect(() => { if (looks.length) pick(); }, [code, looks.length]);   // eslint-disable-line react-hooks/exhaustive-deps

  const rules = useMemo(() => weatherRule(weather), [weather]);
  const lines = useMemo(() => (state.look ? lookLines(state.look, items, picks, rules) : []), [state.look, items, picks, rules]);
  const shownIds = [...new Set(lines.filter((l) => l.shown).map((l) => l.shown.id))];
  // a look worn as it is marks the look; a stand-in or a choice between the look's own things marks each thing worn
  const swapped = state.fallback || lines.some((l) => l.swapped || l.merged || l.added);

  async function wear() {
    setError("");
    try {
      if (!swapped) await api(`/looks/${state.look.id}/wears`, { method: "POST", body: { worn_on: day } });
      else for (const id of shownIds) await api(`/items/${id}/wears`, { method: "POST", body: { worn_on: day } });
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
      <SectionTitle aside={code ? <span className="meta">{state.weatherKept ? `по погоде: ${WEATHERS[code]}` : "вещи подстроены под погоду"}</span> : null}>Что надеть</SectionTitle>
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
            {rules ? <span className="meta">правило погоды: {rules.rule.title}{rules.wet ? `, ${rules.wet.title}` : ""}</span> : null}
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

/** «Погода → что надеть»: today's rule first, all of them a tap away. */
const sign = (t) => (t > 0 ? `+${t}` : `${t}`);

/** A plain picture of the sky by the weather's kind. */
function WeatherIcon({ kind }) {
  const sun = <g><circle cx="24" cy="24" r="8" /><path d="M24 6v5M24 37v5M6 24h5M37 24h5M11 11l3.5 3.5M33.5 33.5L37 37M37 11l-3.5 3.5M14.5 33.5L11 37" /></g>;
  const cloud = <path d="M15 34h19a7 7 0 0 0 0-14 10 10 0 0 0-19 3 5.5 5.5 0 0 0 0 11z" />;
  const drops = <path d="M17 39l-2 5M25 39l-2 5M33 39l-2 5" />;
  const flakes = <path d="M17 40v4M15 42h4M25 40v4M23 42h4M33 40v4M31 42h4" />;
  const fog = <path d="M10 38h28M14 43h20" />;
  const body = { clear: sun, cloudy: cloud, rain: <g>{cloud}{drops}</g>, snow: <g>{cloud}{flakes}</g>, fog: <g>{cloud}{fog}</g> }[kind] || cloud;
  return (
    <svg className="weather-icon" viewBox="0 0 48 48" width="56" height="56" aria-hidden="true" fill="none" stroke="currentColor"
      strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">{body}</svg>
  );
}

/** Now where she is: the sky, the degrees, the city and the rule they pick. */
function WeatherNow({ weather, rules }) {
  if (!weather || weather.error || typeof weather.temp !== "number") {
    return <p className="muted">Погоду сейчас не вижу, поэтому правило не выбрано. Все правила ниже.</p>;
  }
  return (
    <div className="panel weather-now">
      <WeatherIcon kind={weather.kind} />
      <div className="grow min0">
        <div className="weather-temp">{sign(Math.round(weather.temp))}°</div>
        <div className="line-name">{weather.description}</div>
        <div className="meta">{weather.city}</div>
      </div>
      {rules ? (
        <div className="weather-picked">
          <span className="label">правило</span>
          <span className="line-name">{rules.rule.title}</span>
          {rules.wet ? <span className="badge badge-out">{rules.wet.title}</span> : null}
        </div>
      ) : null}
    </div>
  );
}

function WeatherRules({ weather }) {
  const [all, setAll] = useState(false);
  const rules = weatherRule(weather);
  const row = ([label, text]) => <li key={label}><span className="label">{label}</span> {text}</li>;
  return (
    <section className="today-block" aria-label="Погода и что надеть">
      <SectionTitle aside={<button type="button" className="btn btn-quiet" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Свернуть" : "Все правила"}</button>}>
        Погода → что надеть
      </SectionTitle>
      <WeatherNow weather={weather} rules={rules} />
      {rules ? (
        <div className="panel weather-rule">
          <div className="label">что надеть: {rules.rule.title}{rules.wet ? `, ${rules.wet.title}` : ""}</div>
          <ul className="rule-lines">{rules.rule.lines.map(row)}{rules.wet ? rules.wet.lines.map(row) : null}</ul>
        </div>
      ) : null}
      {all ? (
        <div className="rule-all">
          {[...WEATHER_RULES, ...Object.values(WET_RULES)].map((r) => (
            <div key={r.title} className={rules && (r === rules.rule || r === rules.wet) ? "rule-card current" : "rule-card"}>
              <div className="label">{r.title}</div>
              <ul className="rule-lines">{r.lines.map(row)}</ul>
            </div>
          ))}
        </div>
      ) : null}
    </section>
  );
}

function Steps({ routine, done, toggle, locked, uses, items }) {
  return (
    <div className="care-routine">
      <div className="meta">{routine.name}</div>
      <ul className="care-steps">
        {routine.steps.map((step, index) => {
          const key = `${routine.id}-${step.order ?? index + 1}`;
          const thing = step.item_id ? items.get(step.item_id) : null;
          const count = thing ? uses[thing.id] || 0 : 0;
          return (
            <li key={key}>
              <button type="button" className="care-step" aria-pressed={Boolean(done[key])} disabled={locked}
                onClick={() => toggle(routine.id, step.order ?? index + 1)}>
                <span className="care-box" aria-hidden="true">{done[key] ? <Icon name="check" size={16} /> : null}</span>
                <span className="min0">
                  {step.text}
                  {situational(step) ? <span className="meta">по ситуации: не пропуск, если не было повода</span> : null}
                  {thing && thing.uses_per_pack ? <span className="meta">{thing.name}: {count} из {thing.uses_per_pack}</span> : null}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

const markKey = (day, routineId, order) => `${day}|${routineId}-${order}`;

/** Care of the day from the routines' schedules: ticks are kept on the server, the last seven days show how it went,
 * and a step with a thing counts its uses, so a pack near its end goes to «Заканчивается» by itself. */
function Care({ routines, items, now, changed }) {
  const [day, setDay] = useState(now);
  const [marks, setMarks] = useState(() => new Set());
  const [uses, setUses] = useState({});
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const from = addDays(now, -6);
  useEffect(() => {
    let alive = true;
    api(`/care-marks?from=${from}&to=${now}`)
      .then((r) => { if (alive) { setMarks(new Set(r.marks.map((m) => markKey(m.done_on, m.routine_id, m.step_order)))); setUses(r.uses || {}); } })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [from, now]);
  const byId = useMemo(() => new Map(items.map((i) => [i.id, i])), [items]);

  async function toggle(routineId, order) {
    const key = markKey(day, routineId, order);
    const done = !marks.has(key);
    const next = new Set(marks);
    if (done) next.add(key); else next.delete(key);
    setMarks(next); setError(""); setNote("");
    try {
      const r = await api("/care-marks", { method: "PUT", body: { routine_id: routineId, step_order: order, done_on: day, done } });
      if (r.item) {
        setUses((u) => ({ ...u, [r.item.id]: r.item.uses }));
        if (r.item.low_now) { setNote(`«${r.item.name}» заканчивается: замена поднялась в «Купить».`); await changed(); }
      }
    } catch (err) {
      setMarks(marks); setError(err.message);
    }
  }

  if (!routines.length) {
    return (
      <section className="today-block" aria-label="Уход">
        <SectionTitle>Уход</SectionTitle>
        <p className="muted">Рутин пока нет. <a className="accent" href="#/routines">Добавь первую</a>.</p>
      </section>
    );
  }
  const period = periodRoutine(routines);
  const periodNow = periodOn(period);
  async function switchPeriod() {
    const attrs = { ...(period.attrs || {}) };
    if (periodNow) delete attrs.on_since; else attrs.on_since = now;
    setError("");
    try { await api(`/routines/${period.id}`, { method: "PATCH", body: { attrs } }); await changed(); }
    catch (err) { setError(err.message); }
  }
  const parts = careDay(routines, day);
  const week = careWeek(routines, now);
  const rare = offCalendar(routines);
  const done = Object.fromEntries([...marks].filter((k) => k.startsWith(`${day}|`)).map((k) => [k.slice(day.length + 1), true]));
  const history = Array.from({ length: 7 }, (_, n) => {
    const date = addDays(from, n);
    const { due, made } = careTally(routines, date, (id, order) => marks.has(markKey(date, id, order)));
    return { date, weekday: WEEKDAYS[weekdayOf(date)], due, made };
  });
  return (
    <section className="today-block" aria-label="Уход">
      <SectionTitle aside={<a className="meta" href="#/routines">рутины</a>}>Уход</SectionTitle>
      {period ? (
        <button type="button" className="period-switch" role="switch" aria-checked={periodNow} onClick={switchPeriod}>
          <span className="switch-track" aria-hidden="true"><span /></span>
          <span className="min0">
            <span className="line-name">Месячные</span>
            <span className="meta">{periodNow ? "шаги этих дней добавлены в утро, день и вечер, пока не выключишь" : "включи, и шаги этих дней встанут в уход"}</span>
          </span>
        </button>
      ) : null}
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
      {day > now ? <p className="meta">Это день впереди: отметить его можно, когда он наступит.</p> : null}
      {parts.map((group) => (
        <div className="care-part" key={group.part}>
          <div className="label accent">{group.part}</div>
          {group.routines.map((routine) => (
            <Steps key={routine.id} routine={routine} done={done} toggle={toggle} locked={day > now} uses={uses} items={byId} />
          ))}
        </div>
      ))}
      {note ? <p className="note-ok" role="status">{note}</p> : null}
      <ErrorNote>{error}</ErrorNote>
      <div className="label care-history-title">Последние 7 дней</div>
      <div className="care-history" role="group" aria-label="Уход за последние 7 дней">
        {history.map((d) => (
          <button type="button" key={d.date} className="history-day" aria-pressed={d.date === day} onClick={() => setDay(d.date)}
            aria-label={`${d.weekday} ${Number(d.date.slice(8, 10))}: сделано ${d.made} из ${d.due}`}>
            <span className="label">{d.weekday}</span>
            <span className="history-bar" aria-hidden="true"><span style={{ width: `${d.due ? Math.min(100, Math.round((d.made / d.due) * 100)) : 0}%` }} /></span>
            <span className="meta">{d.made}/{d.due}</span>
          </button>
        ))}
      </div>
      {rare.length ? <p className="meta">Реже, по своему графику: {rare.map((r) => r.name.replace(/^реже:\s*/i, "")).join(", ")}.</p> : null}
    </section>
  );
}

/** The next thing to buy: what the plan waits for first, by priority and purchase number. */
function NextBuy({ summary }) {
  const next = nextBuy(summary);
  if (!next) return null;
  const { item, target } = next;
  return (
    <a className="next-buy" href="#/wishlist">
      <span className="grow min0">
        <span className="label accent">купить следующим</span>
        <span className="line-name">{item.name}</span>
        <span className="line-sub">{target ? `${target.category}: есть ${target.have} из ${target.target_qty}` : "из вишлиста"}</span>
      </span>
      <Icon name="right" size={20} />
    </a>
  );
}

/** «пн · 21 декабря» of her day; the server gives it in her time zone. */
function dayTitle(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("ru-RU", { weekday: "short", day: "numeric", month: "long", timeZone: "UTC" })
    .format(new Date(Date.UTC(y, m - 1, d))).replace(",", " ·");
}

export default function Today({ data, changed, onOpen }) {
  const [ctx, setCtx] = useState(undefined);              // undefined while asking; {today, weather} after
  useEffect(() => { let alive = true; todayNow().then((c) => { if (alive) setCtx(c); }); return () => { alive = false; }; }, []);
  const day = ctx?.today || today();
  const weather = ctx?.weather || null;
  const over = [dayTitle(day), weather ? `${sign(Math.round(weather.temp))}° · ${weather.description.toLowerCase()} · ${weather.city}` : ""]
    .filter(Boolean).join(" · ");
  const owned = data.items.filter((i) => i.state === "owned");
  return (
    <>
      <PageTitle over={over}>Сегодня</PageTitle>
      {ctx === undefined ? <p className="muted" role="status">Смотрю погоду там, где ты…</p>
        : (
          <>
            <TodayLook looks={data.looks} items={owned} weather={weather} day={day} changed={changed} onOpen={onOpen} />
            <WeatherRules weather={weather} />
          </>
        )}
      <Care key={day} routines={data.routines} items={data.items} now={day} changed={changed} />
      <NextBuy summary={data.summary} />
    </>
  );
}
