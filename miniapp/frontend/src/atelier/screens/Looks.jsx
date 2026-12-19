import React, { useState } from "react";
import { api } from "../api.js";
import {
  ALL_YEAR, OCCASIONS, REST_DAYS, SEASONS, STATES, WEATHERS, costText, lookGaps, plural, randomLookNote, randomLookQuery,
  seasonOf, seasonsText, today,
} from "../logic.js";
import Select, { choices } from "../Select.jsx";
import { Dot, Empty, ErrorNote, Field, Icon, PageTitle } from "../ui.jsx";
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
        <Dot color={item.color} size={22} />
        <span className="grow min0">
          <span className="line-name">{item.name}</span>
          <span className="meta">{[number ? `№ ${number}` : "", STATES[item.state], entry.free_text].filter(Boolean).join(" · ")}</span>
        </span>
        <span className="price">{costText(item)}</span>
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

/** The words around a formula; the formula itself comes from the import. Clearing a field is saving it empty. */
function LookForm({ look, save, onClose }) {
  const [form, setForm] = useState({
    scenario: look.scenario || "", seasons: [...look.seasons], weather: look.weather || "", notes: look.notes || "",
  });
  const [error, setError] = useState("");
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });
  async function submit(e) {
    e.preventDefault();
    try {
      await save({ scenario: form.scenario.trim() || null, seasons: form.seasons, weather: form.weather.trim() || null, notes: form.notes.trim() || null });
      onClose();
    } catch (err) { setError(err.message); }
  }
  return (
    <form className="inline-form" aria-label="Правка образа" onSubmit={submit}>
      <Field label="Сценарий" wide><textarea rows={2} value={form.scenario} onChange={set("scenario")} maxLength={1000} /></Field>
      <Select label="Сезон" wide multiple value={form.seasons} onChange={(seasons) => setForm({ ...form, seasons })} placeholder="не задан"
        options={choices(SEASONS)} action={{ label: "круглый год", onSelect: () => setForm((f) => ({ ...f, seasons: ALL_YEAR })) }} />
      <Field label="Погода" wide><input value={form.weather} onChange={set("weather")} maxLength={200} /></Field>
      <Field label="Заметки" wide><textarea rows={4} value={form.notes} onChange={set("notes")} maxLength={8000} /></Field>
      <ErrorNote>{error}</ErrorNote>
      <div className="row">
        <button type="submit" className="btn btn-fill">Сохранить</button>
        <button type="button" className="btn btn-quiet" onClick={onClose}>Отмена</button>
      </div>
    </form>
  );
}

/** A look for today, at random among those that fit the occasion, season and weather and have rested. */
function TodayLook({ changed, onOpen }) {
  const [filters, setFilters] = useState({ scenario: "", season: seasonOf(), weather: "", gap: 7 });
  const [result, setResult] = useState(null);
  const [worn, setWorn] = useState(false);
  const [error, setError] = useState("");
  const set = (key) => (value) => setFilters({ ...filters, [key]: value });
  async function pick() {
    setError(""); setWorn(false);
    try { setResult(await api(`/looks/random${randomLookQuery(filters)}`)); } catch (err) { setError(err.message); }
  }
  async function wear() {
    setError("");
    try { await api(`/looks/${result.look.id}/wears`, { method: "POST", body: { worn_on: today() } }); setWorn(true); await changed(); }
    catch (err) { setError(err.message); }
  }
  const look = result?.look;
  return (
    <section className="panel today-look" aria-label="Образ на сегодня">
      <div className="label">Образ на сегодня</div>
      <div className="chips" role="group" aria-label="Повод">
        {OCCASIONS.map((word) => (
          <button type="button" key={word} className="tag chip" aria-pressed={filters.scenario === word}
            onClick={() => set("scenario")(filters.scenario === word ? "" : word)}>{word}</button>
        ))}
      </div>
      <Field label="Или свой повод"><input value={filters.scenario} onChange={(e) => set("scenario")(e.target.value)} maxLength={200} /></Field>
      <Select label="Сезон" value={filters.season} onChange={set("season")} placeholder="любой" options={choices(SEASONS, "любой")} />
      <Select label="Погода" value={filters.weather} onChange={set("weather")} placeholder="любая" options={choices(WEATHERS, "любая")} />
      <Select label="Не повторять вещи" value={String(filters.gap)} onChange={(gap) => set("gap")(Number(gap))}
        options={REST_DAYS.map((n) => ({ value: String(n), label: n ? `${n} ${plural(n, "день", "дня", "дней")}` : "можно повторять" }))} />
      <div className="row">
        <button type="button" className="btn btn-fill" onClick={pick}>{result ? "Другой образ" : "Подобрать"}</button>
      </div>
      {result && !look ? <p className="meta">{randomLookNote(result)}</p> : null}
      {look ? (
        <>
          <div>
            <div className="line-name">{look.title}</div>
            <div className="line-sub">{[look.scenario, seasonsText(look.seasons), look.weather].filter(Boolean).join(" · ")}</div>
          </div>
          <ol className="entries">{look.entries.map((entry) => <Entry key={entry.position} entry={entry} onOpen={onOpen} />)}</ol>
          {randomLookNote(result) ? <p className="meta">{randomLookNote(result)}</p> : null}
          {result.recent.length ? <p className="meta">Недавно надевала: {result.recent.map((r) => r.name).join(", ")}</p> : null}
          <div className="row">
            <button type="button" className="btn btn-line" disabled={worn} onClick={wear}>{worn ? "Отмечено: надела" : "Надела этот образ"}</button>
          </div>
        </>
      ) : null}
      <ErrorNote>{error}</ErrorNote>
    </section>
  );
}

/** Outfit formulas: they come from the import; the words around them can be filled in here. */
export default function Looks({ looks, changed, onOpen }) {
  const [open, setOpen] = useState(null);
  const [editing, setEditing] = useState(null);
  return (
    <>
      <PageTitle>Образы</PageTitle>
      <LookTabs current="looks" />
      {looks.length === 0 ? (
        <Empty title="Образов пока нет">Формулы появятся после импорта: открой «Импорт», проверь черновики и запиши их.</Empty>
      ) : (
        <>
        <TodayLook changed={changed} onOpen={onOpen} />
        <div className="look-list">
          {looks.map((look) => {
            const missing = look.entries.filter((e) => !["owned", "rejected"].includes(e.item?.state) && (e.item || e.purchase_no)).length;
            const facts = [look.scenario, seasonsText(look.seasons), look.weather].filter(Boolean);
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
                {open === look.id ? (
                  <>
                    <ol className="entries">
                      {look.entries.map((entry) => <Entry key={entry.position} entry={entry} onOpen={onOpen} />)}
                    </ol>
                    {look.notes ? <p className="prewrap">{look.notes}</p> : null}
                    {editing === look.id ? <LookForm look={look} save={save} onClose={() => setEditing(null)} /> : (
                      <>
                        <button type="button" className="btn btn-quiet" onClick={() => setEditing(look.id)}><Icon name="edit" size={16} /> Править</button>
                        <Unfilled fields={lookGaps(look)} save={save} />
                      </>
                    )}
                  </>
                ) : null}
              </article>
            );
          })}
        </div>
        </>
      )}
    </>
  );
}
