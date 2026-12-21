import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { MEASURE_UNITS, chartPoints, day, groupMeasurements, measureDay, measureJournal, num, pagesOf, parsePrice, plural, today } from "../logic.js";
import Select from "../Select.jsx";
import { ConfirmButton, ErrorNote, Field, Icon, PageTitle, SectionTitle, SubNav } from "../ui.jsx";

const CHART = { width: 280, height: 56, pad: 5 };

/** The change over time, as it is: no goals, bands or verdicts. One point draws nothing. */
function Chart({ group }) {
  const points = chartPoints(group.history, CHART.width, CHART.height, CHART.pad);
  if (!points) return null;
  const first = group.history[group.history.length - 1];
  const label = `${group.name}: ${group.history.length} замеров, ${day(first.measured_on)} — ${day(group.latest.measured_on)}, `
    + `от ${num(first.value)} до ${num(group.latest.value)} ${group.unit}`;
  return (
    <svg className="chart" viewBox={`0 0 ${CHART.width} ${CHART.height}`} role="img" aria-label={label}>
      <polyline points={points.map((p) => p.join(",")).join(" ")} />
      {points.map(([x, y]) => <circle key={x} cx={x} cy={y} r="2.5" />)}
    </svg>
  );
}

function NewType({ onSaved, onCancel }) {
  const [name, setName] = useState("");
  const [unit, setUnit] = useState("см");
  const [error, setError] = useState("");
  const input = useRef(null);
  // after the dropdown (or its sheet) has gone, so focus is not taken back by it
  useEffect(() => {
    const timer = setTimeout(() => input.current?.focus(), 0);
    return () => clearTimeout(timer);
  }, []);

  async function submit(e) {
    e.preventDefault();
    if (!name.trim()) return setError("Нужно название");
    try { await onSaved(await api("/measure-types", { method: "POST", body: { name: name.trim(), unit } })); }
    catch (err) { setError(err.message); }
    return undefined;
  }
  return (
    <form className="inline-form new-type" onSubmit={submit} noValidate aria-label="Новое измерение">
      <div className="field">
        <label htmlFor="new-type-name">Название</label>
        <input id="new-type-name" ref={input} value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
      </div>
      <Select label="Единица" value={unit} onChange={setUnit} options={MEASURE_UNITS.map((u) => ({ value: u, label: u }))} />
      <ErrorNote>{error}</ErrorNote>
      <div className="row">
        <button type="submit" className="btn btn-fill">Добавить измерение</button>
        <button type="button" className="btn btn-quiet" onClick={onCancel}>Отмена</button>
      </div>
    </form>
  );
}

export default function Measurements({ types, rows, changed }) {
  const [form, setForm] = useState({ type: "", value: "", measured_on: today(), note: "", approx: false });
  const [adding, setAdding] = useState(false);
  const [writing, setWriting] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(null);
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });
  const kind = types.find((t) => String(t.id) === form.type);

  async function add(e) {
    e.preventDefault();
    const value = parsePrice(form.value);
    if (!kind) return setError("Выбери измерение");
    if (value === null || Number.isNaN(value)) return setError("Значение — число");
    try {
      await api("/measurements", { method: "POST", body: { type_id: kind.id, value, measured_on: form.measured_on, note: form.note.trim() || null, date_precision: form.approx ? "approx" : "exact" } });
      setForm({ ...form, value: "", note: "", approx: false });   // the date stays: a fitting is several values of one day
      setError("");
      await changed();
    } catch (err) { setError(err.message); }
    return undefined;
  }

  const journal = measureJournal(rows, types);
  return (
    <>
      <PageTitle over={rows.length ? `журнал: ${journal.length} ${plural(journal.length, "день", "дня", "дней")} замеров` : null}
        action={<button type="button" className="btn btn-fill" aria-expanded={writing} onClick={() => setWriting(!writing)}>Новый замер</button>}>
        Мерки
      </PageTitle>
      <SubNav label="Я" pages={pagesOf("me")} current="measurements" />
      {writing ? <section className="panel measurements measure-write">{writeForm()}</section> : null}
      {rows.length === 0 ? <p className="lead">Замеров пока нет. Нажми «Новый замер» и запиши первый — дальше будет видна динамика.</p> : null}
      {rows.length ? (
      <section className="panel measurements">
      <SectionTitle>Сейчас</SectionTitle>
      <div className="measure-grid">
        {groupMeasurements(rows, types).map((group) => (
          <article className="measure" key={group.type_id}>
            <button type="button" className="line-btn" aria-expanded={open === group.type_id}
              onClick={() => setOpen(open === group.type_id ? null : group.type_id)}>
              <Icon name={open === group.type_id ? "down" : "right"} size={18} />
              <span className="grow min0">
                <span className="line-name">{group.name}</span>
                <span className="meta">{measureDay(group.latest)}</span>
              </span>
              {group.delta === null ? null : <span className="meta delta">{group.delta > 0 ? "+" : ""}{num(group.delta)}</span>}
              <span className="price">{num(group.latest.value)} {group.unit}</span>
            </button>
            <Chart group={group} />
            {open === group.type_id ? group.history.map((row) => (
              <div className="measure-row" key={row.id}>
                <span className="grow min0">
                  <span className="meta">{measureDay(row)}</span>
                  {row.note ? <span className="line-sub">{row.note}</span> : null}
                </span>
                <span className="price">{num(row.value)} {group.unit}</span>
                <ConfirmButton className="icon-btn" label={`Удалить замер от ${day(row.measured_on)}`} confirm="Удалить?"
                  onConfirm={async () => { await api(`/measurements/${row.id}`, { method: "DELETE" }); await changed(); }}>
                  <Icon name="trash" size={18} />
                </ConfirmButton>
              </div>
            )) : null}
          </article>
        ))}
      </div>
      </section>
      ) : null}
      {journal.length ? (
        <section className="panel measurements">
          <SectionTitle>Журнал</SectionTitle>
          <ol className="journal">
            {journal.map((entry) => (
              <li key={entry.date} className="journal-day">
                <span className="journal-date">{entry.approx ? "≈ " : ""}{day(entry.date)}</span>
                <span className="journal-values">
                  {entry.rows.map((row) => (
                    <span key={row.id} className="journal-value" title={row.note || undefined}>
                      <span className="meta">{row.name}</span> {num(row.value)} {row.unit}
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
    </>
  );

  function writeForm() {
    return (
      <>
      {adding ? (
        <NewType onCancel={() => setAdding(false)}
          onSaved={async (created) => {
            await changed();
            setForm((f) => ({ ...f, type: String(created.id) }));
            setAdding(false);
          }} />
      ) : null}
      <form className="inline-form measure-form" onSubmit={add} noValidate aria-label="Новый замер">
        <Select label="Измерение" wide value={form.type} placeholder="выбери измерение"
          options={types.map((t) => ({ value: String(t.id), label: `${t.name}, ${t.unit}` }))}
          onChange={(type) => { setError(""); setForm({ ...form, type }); }}
          action={{ label: "+ новое измерение", onSelect: () => setAdding(true) }} />
        <Field label={kind ? `Значение, ${kind.unit}` : "Значение"}><input inputMode="decimal" value={form.value} onChange={set("value")} /></Field>
        <Field label="Дата"><input type="date" value={form.measured_on} onChange={set("measured_on")} required /></Field>
        <label className="check-all field-wide">
          <input type="checkbox" checked={form.approx} onChange={(e) => setForm({ ...form, approx: e.target.checked })} />
          <span>Дата примерная</span>
        </label>
        <Field label="Заметка" wide><input value={form.note} onChange={set("note")} maxLength={300} /></Field>
        <ErrorNote>{error}</ErrorNote>
        <div className="row">
          <button type="submit" className="btn btn-fill">Записать замер</button>
          <button type="button" className="btn btn-quiet" onClick={() => setWriting(false)}>Готово</button>
        </div>
      </form>
      </>
    );
  }
}
