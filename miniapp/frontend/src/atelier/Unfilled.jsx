import React, { useState } from "react";
import { ALL_YEAR, AREAS, CURRENCIES, SEASONS, gapPatch, isBlank } from "./logic.js";
import ColorPicker from "./ColorPicker.jsx";
import Material from "./Material.jsx";
import Select, { choices } from "./Select.jsx";
import { ErrorNote, Field, Icon } from "./ui.jsx";

const MANY = ["seasons", "areas"];

/** One empty field with its own control. A closed list saves on choosing; what is typed or ticked has a button. */
function Gap({ field, wishlist, materials, save }) {
  const [value, setValue] = useState(MANY.includes(field.kind) ? [] : "");
  const [currency, setCurrency] = useState("RUB");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function send(next = value) {
    const { body, error: problem } = gapPatch(field, next, currency);
    setError(problem || "");
    if (!body) return;
    setBusy(true);
    try { await save(body); } catch (err) { setError(err.message); }
    setBusy(false);
  }
  const type = (e) => setValue(e.target.value);

  let control;
  if (field.kind === "choice") {
    control = <Select label={field.label} wide value={value} placeholder="выбрать…" options={choices(field.options)}
      onChange={(next) => { setValue(next); send(next); }} />;
  } else if (field.kind === "color") {
    control = <ColorPicker label={field.label} value={value} onChange={(next) => { setValue(next); send(next); }} />;
  } else if (field.kind === "seasons") {
    control = (
      <>
        <Select label={field.label} wide multiple value={value} onChange={setValue} placeholder="выбрать…" options={choices(SEASONS)} />
        <button type="button" className="btn btn-line" disabled={busy} onClick={() => send(ALL_YEAR)}>Круглый год</button>
      </>
    );
  } else if (field.kind === "areas") {
    control = <Select label={field.label} wide multiple value={value} onChange={setValue} placeholder="выбрать…"
      options={AREAS.map((area) => ({ value: area, label: area }))} />;
  } else if (field.kind === "material") {
    control = <Material value={value} known={materials} onChange={setValue} />;
  } else if (field.kind === "price") {
    control = (
      <>
        <Field label={wishlist ? field.label : `${field.label} покупки`} hint={wishlist ? "в сумме заменит цену из ссылок" : undefined}>
          <input inputMode="decimal" value={value} onChange={type} />
        </Field>
        <Select label="Валюта" value={currency} onChange={setCurrency} options={choices(CURRENCIES)} />
      </>
    );
  } else if (field.kind === "long") {
    control = <Field label={field.label} wide><textarea rows={2} value={value} onChange={type} maxLength={field.max} /></Field>;
  } else {
    control = (
      <Field label={field.label} hint={field.hint} wide>
        <input type={field.kind === "date" ? "date" : "text"} inputMode={field.kind === "count" ? "numeric" : undefined}
          value={value} onChange={type} maxLength={field.max} />
      </Field>
    );
  }

  return (
    <form className="inline-form gap" aria-label={field.label} noValidate onSubmit={(e) => { e.preventDefault(); send(); }}>
      {control}
      <ErrorNote>{error}</ErrorNote>
      {field.kind !== "choice" && field.kind !== "color" && !isBlank(value)
        ? <button type="submit" className="btn btn-fill" disabled={busy}>Сохранить</button> : null}
    </form>
  );
}

/** The folded block of what is not filled yet. `save` gets the PATCH body of one field. */
export default function Unfilled({ fields, save, materials = [], wishlist = false }) {
  const [open, setOpen] = useState(false);
  if (!fields.length) return null;
  return (
    <section className="unfilled">
      <button type="button" className="line-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name={open ? "down" : "right"} size={18} />
        <span className="grow">Не заполнено ({fields.length})</span>
      </button>
      {/* hidden, not removed: folding must not lose what was typed */}
      <div className="gaps" hidden={!open}>
        {fields.map((field) => <Gap key={field.key} field={field} wishlist={wishlist} materials={materials} save={save} />)}
      </div>
    </section>
  );
}
