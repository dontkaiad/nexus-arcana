import React, { useState } from "react";
import { api } from "../api.js";
import { PROFILE, pagesOf, paletteLine, textBlocks } from "../logic.js";
import { Dot, ErrorNote, Field, PageTitle, SectionTitle, SubNav } from "../ui.jsx";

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
  const palette = code === "palette" && data?.entries.length > 0;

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
          {palette ? (
            <>
              <ul className="palette-lines">{data.entries.map((line) => <PaletteLine key={line} line={line} />)}</ul>
              {/* the colours are already above as swatches: a table of the same roles would show them twice */}
              {data.content ? <div className="palette-note"><RichText text={data.content} skipTables /></div> : null}
            </>
          ) : (
            <>
              {data?.content ? <RichText text={data.content} /> : null}
              {data?.entries.length ? <ul className="entries">{data.entries.map((line) => <li key={line}>{line}</li>)}</ul> : null}
            </>
          )}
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

function Runs({ runs }) {
  return runs.map((run, i) => (run.bold ? <strong key={i}>{run.text}</strong> : <React.Fragment key={i}>{run.text}</React.Fragment>));
}

/** A section's text: paragraphs and Markdown tables, as the import and agents write them. */
function RichText({ text, skipTables = false }) {
  return textBlocks(text).filter((block) => !(skipTables && block.kind === "table")).map((block, i) => (block.kind === "table" ? (
    <div key={i} className="table-wrap">
      <table className="rich-table">
        <thead><tr>{block.rows[0].map((cell, j) => <th key={j}><Runs runs={cell} /></th>)}</tr></thead>
        <tbody>{block.rows.slice(1).map((row, r) => (
          <tr key={r}>{row.map((cell, j) => <td key={j}><Runs runs={cell} /></td>)}</tr>
        ))}</tbody>
      </table>
    </div>
  ) : <p key={i} className="prewrap"><Runs runs={block.runs} /></p>));
}

/** «База: Void black, Khaki (низ, обувь)»: a swatch for each colour, the role and the note. */
function PaletteLine({ line }) {
  const { role, colors, note } = paletteLine(line);
  return (
    <li className="palette-line">
      <span className="swatches" aria-hidden="true">{colors.map((c) => <Dot key={c.name} color={c.hex || c.name} size={22} />)}</span>
      <span className="min0">
        {role ? <span className="label">{role}</span> : null}
        <span className="palette-names">{colors.map((c) => c.name).join(", ")}</span>
        {note ? <span className="meta">{note}</span> : null}
      </span>
    </li>
  );
}

export default function Profile({ sections, changed }) {
  const byCode = Object.fromEntries(sections.map((s) => [s.section, s]));
  return (
    <>
      <PageTitle>Профиль</PageTitle>
      <SubNav label="Я" pages={pagesOf("me")} current="profile" />
      {!sections.length ? <p className="lead">Профиль пока пуст — заполни профиль, с любой секции.</p> : null}
      <div className="profile-grid">
        {Object.keys(PROFILE).map((code) => <Section key={code} code={code} data={byCode[code]} changed={changed} />)}
      </div>
    </>
  );
}
