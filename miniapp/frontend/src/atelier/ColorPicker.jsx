import React, { useId } from "react";
import { COLOR_CATEGORIES } from "./logic.js";
import { Dot } from "./ui.jsx";

/** The colour category of a thing: one swatch out of the fixed list. Pressing the chosen one again clears it. */
export default function ColorPicker({ value, onChange, label = "Цвет", hint }) {
  const id = useId();
  return (
    <div className="field field-wide">
      <span className="label" id={id}>{label}</span>
      <div className="color-picker" role="radiogroup" aria-labelledby={id}>
        {COLOR_CATEGORIES.map(([code, name, hex]) => (
          <button key={code} type="button" role="radio" aria-checked={value === code}
            className={value === code ? "color-chip chosen" : "color-chip"}
            onClick={() => onChange(value === code ? "" : code)}>
            <Dot hex={hex} size={14} /> {name}
          </button>
        ))}
      </div>
      {hint ? <span className="hint">{hint}</span> : null}
    </div>
  );
}
