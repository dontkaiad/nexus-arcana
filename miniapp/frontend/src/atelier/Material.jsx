import React, { useEffect, useRef, useState } from "react";
import { materialOptions } from "./logic.js";
import Select from "./Select.jsx";
import { Field } from "./ui.jsx";

/** One material from the list, or an own one typed in. What is typed is the value at once: nothing to confirm. */
export default function Material({ value, known, onChange }) {
  const [typing, setTyping] = useState(false);
  const input = useRef(null);
  useEffect(() => {
    if (!typing) return undefined;
    const timer = setTimeout(() => input.current?.focus(), 0);      // after the dropdown has gone
    return () => clearTimeout(timer);
  }, [typing]);
  return (
    <>
      <Select label="Материал" value={value} placeholder="не задан" options={materialOptions(known, value)}
        onChange={(next) => { setTyping(false); onChange(next); }}
        action={{ label: "+ добавить свой", onSelect: () => { onChange(""); setTyping(true); } }} />
      {typing ? (
        <Field label="Свой материал">
          <input ref={input} value={value} maxLength={200} onChange={(e) => onChange(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
        </Field>
      ) : null}
    </>
  );
}
