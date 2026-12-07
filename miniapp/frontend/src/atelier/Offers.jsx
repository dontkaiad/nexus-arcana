import React from "react";
import { CURRENCIES, offerRows, setOffer, shopFromUrl } from "./logic.js";
import Select, { choices } from "./Select.jsx";
import { Field } from "./ui.jsx";

/** Shop links or analogs of a draft: each price is a number with its currency. The JSON below keeps the rest editable. */
export default function Offers({ label, text, onChange }) {
  const rows = offerRows(text);
  return (
    <fieldset className="offers">
      <legend className="label">{label}</legend>
      {(rows || []).map((offer, index) => {
        const name = offer.name || offer.shop || shopFromUrl(offer.url || "") || `№ ${index + 1}`;
        const write = (key) => (value) => onChange(setOffer(text, index, key, value));
        const unknown = offer.currency && !CURRENCIES[offer.currency] ? [{ value: offer.currency, label: offer.currency }] : [];
        return (
          <div className="offer" role="group" aria-label={name} key={index}>
            <div className="meta break">{name}</div>
            <Field label="Цена"><input inputMode="decimal" value={offer.price ?? ""} onChange={(e) => write("price")(e.target.value)} /></Field>
            <Select label="Валюта" value={offer.currency || "RUB"} onChange={write("currency")} options={[...unknown, ...choices(CURRENCIES)]} />
          </div>
        );
      })}
      <details open={!rows}>
        <summary>всё поле (JSON): ссылка, магазин и прочее</summary>
        <textarea aria-label={`${label}, JSON`} className="mono" rows={Math.min(10, Math.max(3, text.split("\n").length))}
          value={text} onChange={(e) => onChange(e.target.value)} />
      </details>
    </fieldset>
  );
}
