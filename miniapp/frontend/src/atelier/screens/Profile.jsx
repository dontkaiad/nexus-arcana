import React, { useState } from "react";
import { api } from "../api.js";
import { PROFILE, day, groupMeasurements, num, parsePrice, today } from "../logic.js";
import { ConfirmButton, Dot, ErrorNote, Field, Icon, PageTitle, SectionTitle } from "../ui.jsx";

const HINTS = {
  color_type: "Какие оттенки и контраст тебе идут.",
  figure: "Что подчёркивать и что уравновешивать.",
  wear_rules: "Свои правила: что с чем, что никогда.",
  palette: "Цвета, из которых собирается гардероб. По одному в строке.",
};
const METRICS = ["рост", "вес", "грудь", "талия", "бёдра", "плечи", "стопа"];

function Section({ code, data, changed }) {
  const [form, setForm] = useState(null);
  const [error, setError] = useState("");
  const empty = !data || (!data.content && !data.entries.length);

  async function save(e) {
    e.preventDefault();
    const entries = form.entries.split("\n").map((line) => line.trim()).filter(Boolean);
    try {
      if (!form.content.trim() && !entries.length) {
        if (data) await api(`/profile/${code}`, { method: "DELETE" });
      } else {
        await api(`/profile/${code}`, { method: "PUT", body: { content: form.content, entries } });
      }
      setForm(null);
      await changed();
    } catch (err) { setError(err.message); }
  }

  return (
    <section className="panel">
      <SectionTitle>{PROFILE[code]}</SectionTitle>
      {form ? (
        <form className="inline-form" onSubmit={save}>
          <Field label="Описание" wide><textarea rows={4} value={form.content} maxLength={4000} autoFocus onChange={(e) => setForm({ ...form, content: e.target.value })} /></Field>
          <Field label={code === "palette" ? "Цвета, по одному в строке" : "Пункты, по одному в строке"} wide>
            <textarea rows={4} value={form.entries} onChange={(e) => setForm({ ...form, entries: e.target.value })} />
          </Field>
          <ErrorNote>{error}</ErrorNote>
          <div className="row">
            <button type="submit" className="btn btn-fill">Сохранить</button>
            <button type="button" className="btn btn-quiet" onClick={() => setForm(null)}>Отмена</button>
          </div>
        </form>
      ) : (
        <>
          {empty ? <p className="muted">{HINTS[code]}</p> : null}
          {data?.content ? <p className="prewrap">{data.content}</p> : null}
          {data?.entries.length ? (code === "palette" ? (
            <div className="legend">{data.entries.map((c) => <span key={c}><Dot color={c} size={22} /> {c}</span>)}</div>
          ) : (
            <ul className="entries">{data.entries.map((line) => <li key={line}>{line}</li>)}</ul>
          )) : null}
          <button type="button" className={empty ? "btn btn-accent-line" : "btn btn-quiet"}
            aria-label={`${empty ? "Заполнить" : "Изменить"}: ${PROFILE[code]}`}
            onClick={() => { setError(""); setForm({ content: data?.content || "", entries: (data?.entries || []).join("\n") }); }}>
            {empty ? "Заполнить" : "Изменить"}
          </button>
        </>
      )}
    </section>
  );
}

function Measurements({ rows, changed }) {
  const blank = { measured_on: today(), metric: "", value: "", unit: "см" };
  const [form, setForm] = useState(blank);
  const [error, setError] = useState("");
  const [open, setOpen] = useState("");
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  async function add(e) {
    e.preventDefault();
    const value = parsePrice(form.value);
    if (!form.metric.trim()) return setError("Что измеряем?");
    if (value === null || Number.isNaN(value)) return setError("Значение — число");
    try {
      await api("/measurements", { method: "POST", body: { ...form, value } });
      setForm({ ...blank, measured_on: form.measured_on, unit: form.unit });
      setError("");
      await changed();
    } catch (err) { setError(err.message); }
    return undefined;
  }

  return (
    <section className="panel measurements">
      <SectionTitle>Мерки</SectionTitle>
      {rows.length === 0 ? <p className="muted">Мерок пока нет. Запиши первую — дальше будет видна история.</p> : null}
      {groupMeasurements(rows).map((group) => (
        <div className="measure" key={group.metric}>
          <button type="button" className="line-btn" aria-expanded={open === group.metric} onClick={() => setOpen(open === group.metric ? "" : group.metric)}>
            <Icon name={open === group.metric ? "down" : "right"} size={18} />
            <span className="grow line-name">{group.metric}</span>
            {group.delta ? <span className="meta">{group.delta > 0 ? "+" : ""}{num(group.delta)}</span> : null}
            <span className="price">{num(group.latest.value)} {group.latest.unit}</span>
          </button>
          {open === group.metric ? group.history.map((row) => (
            <div className="measure-row" key={row.id}>
              <span className="meta grow">{day(row.measured_on)}</span>
              <span className="price">{num(row.value)} {row.unit}</span>
              <ConfirmButton className="icon-btn" label={`Удалить запись от ${day(row.measured_on)}`} confirm="Удалить?"
                onConfirm={async () => { await api(`/measurements/${row.id}`, { method: "DELETE" }); await changed(); }}>
                <Icon name="trash" size={18} />
              </ConfirmButton>
            </div>
          )) : null}
        </div>
      ))}
      <form className="inline-form measure-form" onSubmit={add} noValidate>
        <Field label="Что"><input value={form.metric} onChange={set("metric")} list="metrics" maxLength={40} /></Field>
        <datalist id="metrics">{METRICS.map((m) => <option key={m} value={m} />)}</datalist>
        <Field label="Значение"><input inputMode="decimal" value={form.value} onChange={set("value")} /></Field>
        <Field label="Единица"><select value={form.unit} onChange={set("unit")}><option>см</option><option>кг</option></select></Field>
        <Field label="Дата"><input type="date" value={form.measured_on} onChange={set("measured_on")} required /></Field>
        <ErrorNote>{error}</ErrorNote>
        <button type="submit" className="btn btn-fill">Записать мерку</button>
      </form>
    </section>
  );
}

export default function Profile({ sections, measurements, changed }) {
  const byCode = Object.fromEntries(sections.map((s) => [s.section, s]));
  return (
    <>
      <PageTitle>Профиль</PageTitle>
      {!sections.length && !measurements.length ? <p className="lead">Профиль пока пуст — заполни профиль, с любой секции.</p> : null}
      <div className="profile-grid">
        {Object.keys(PROFILE).map((code) => <Section key={code} code={code} data={byCode[code]} changed={changed} />)}
      </div>
      <Measurements rows={measurements} changed={changed} />
    </>
  );
}
