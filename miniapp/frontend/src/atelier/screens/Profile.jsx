import React, { useState } from "react";
import { api } from "../api.js";
import { PROFILE } from "../logic.js";
import { Dot, ErrorNote, Field, PageTitle, SectionTitle } from "../ui.jsx";
import Measurements from "./Measurements.jsx";

const HINTS = {
  color_type: "Какие оттенки и контраст тебе идут.",
  figure: "Что подчёркивать и что уравновешивать.",
  wear_rules: "Свои правила: что с чем, что никогда.",
  palette: "Цвета, из которых собирается гардероб. По одному в строке.",
};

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

export default function Profile({ sections, measureTypes, measurements, changed }) {
  const byCode = Object.fromEntries(sections.map((s) => [s.section, s]));
  return (
    <>
      <PageTitle>Профиль</PageTitle>
      {!sections.length && !measurements.length ? <p className="lead">Профиль пока пуст — заполни профиль, с любой секции.</p> : null}
      <div className="profile-grid">
        {Object.keys(PROFILE).map((code) => <Section key={code} code={code} data={byCode[code]} changed={changed} />)}
      </div>
      <Measurements types={measureTypes} rows={measurements} changed={changed} />
    </>
  );
}
