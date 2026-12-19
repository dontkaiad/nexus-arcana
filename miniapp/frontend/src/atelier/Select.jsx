import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { moveIndex, typeaheadIndex } from "./logic.js";
import { Icon, useMediaQuery } from "./ui.jsx";

const SWIPE_CLOSE_PX = 80;
const PANEL_MAX_PX = 320;

/** Where the desktop panel goes: under the field, above it only when there is no room below. */
function place(trigger) {
  const rect = trigger.getBoundingClientRect();
  const below = window.innerHeight - rect.bottom - 12;
  const above = rect.top - 12;
  const up = below < 220 && above > below;
  return {
    left: rect.left, minWidth: rect.width, maxHeight: Math.min(PANEL_MAX_PX, up ? above : below),
    ...(up ? { bottom: window.innerHeight - rect.top + 4 } : { top: rect.bottom + 4 }),
  };
}

/** The only dropdown of the dashboard. A panel under the field; a bottom sheet on a phone.
 *  options: [{value, label}]; value: string, or an array with `multiple`; action: {label, onSelect} ("+ new …").
 *  quietLabel: the label is read out but not shown (the row around the field already names it). */
export default function Select({
  label, value, onChange, options, multiple = false, placeholder = "не выбрано", emptyText = "Пока пусто",
  action, hint, wide, quietLabel = false,
}) {
  const phone = useMediaQuery("(max-width: 700px)");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [style, setStyle] = useState(null);
  const id = useId();
  const root = useRef(null);
  const trigger = useRef(null);
  const list = useRef(null);
  const sheet = useRef(null);
  const box = useRef(null);
  const typed = useRef({ text: "", at: 0 });
  const swipe = useRef(null);

  const chosen = multiple ? value : [value];
  const labels = options.map((o) => o.label);
  const count = options.length + (action ? 1 : 0);
  const shown = options.filter((o) => chosen.includes(o.value)).map((o) => o.label).join(", ");

  function show() {
    const first = options.findIndex((o) => chosen.includes(o.value));
    setActive(first < 0 ? 0 : first);
    setOpen(true);
  }

  function close(refocus = true) {
    if (sheet.current?.open) sheet.current.close();      // the field stays inert while the sheet is modal
    setOpen(false);
    if (refocus) trigger.current?.focus({ preventScroll: true });     // a plain focus() drags the page back to the field
  }

  function pick(index) {
    if (action && index === options.length) {
      close(false);
      action.onSelect();
      return;
    }
    const option = options[index];
    if (!option) return;
    if (multiple) {
      onChange(value.includes(option.value) ? value.filter((v) => v !== option.value) : [...value, option.value]);
    } else {
      close();
      onChange(option.value);
    }
  }

  function typeahead(char) {
    const now = Date.now();
    const text = now - typed.current.at > 600 ? char : typed.current.text + char;
    typed.current = { text, at: now };
    const found = typeaheadIndex(labels, text, active);
    if (found >= 0) setActive(found);
  }

  function onTriggerKey(e) {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
      e.preventDefault();
      trigger.current.scrollIntoView({ block: "nearest" });        // the field may have been scrolled away
      show();
    } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      trigger.current.scrollIntoView({ block: "nearest" });
      show();
      typeahead(e.key);
    }
  }

  function onListKey(e) {
    if (e.key === "Escape") {
      e.preventDefault();                                // and not the dialog behind the list
      e.stopPropagation();
      close();
    } else if (e.key === "Tab") {
      close();
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      pick(active);
    } else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) {
      e.preventDefault();
      setActive(moveIndex(active, e.key, count));
    } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      typeahead(e.key);
    }
  }

  useLayoutEffect(() => {
    if (!open) return undefined;
    if (phone) {
      if (sheet.current && !sheet.current.open) sheet.current.showModal();
      list.current?.focus({ preventScroll: true });
      return undefined;
    }
    const update = () => setStyle(place(trigger.current));
    const scrolled = () => {
      const rect = trigger.current.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > window.innerHeight) close();      // no open list nobody can see
      else update();
    };
    const outside = (e) => { if (!root.current.contains(e.target)) setOpen(false); };
    update();
    window.addEventListener("scroll", scrolled, true);
    window.addEventListener("resize", update);
    document.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("scroll", scrolled, true);
      window.removeEventListener("resize", update);
      document.removeEventListener("pointerdown", outside);
    };
  }, [open, phone]);

  const panelReady = open && !phone && style !== null;
  useEffect(() => { if (panelReady) list.current?.focus({ preventScroll: true }); }, [panelReady]);
  // only the list scrolls to its active option: scrollIntoView would move the page too
  useEffect(() => {
    const option = open ? document.getElementById(`${id}-o${active}`) : null;
    if (!option || !list.current) return;
    const row = option.getBoundingClientRect();
    const frame = list.current.getBoundingClientRect();
    if (row.top < frame.top) list.current.scrollTop -= frame.top - row.top;
    else if (row.bottom > frame.bottom) list.current.scrollTop += row.bottom - frame.bottom;
  }, [open, active, id, panelReady]);

  function onTouchStart(e) {
    const scrolled = list.current && list.current.contains(e.target) && list.current.scrollTop > 0;
    swipe.current = scrolled ? null : { from: e.touches[0].clientY, by: 0 };
  }
  function onTouchMove(e) {
    if (!swipe.current) return;
    swipe.current.by = Math.max(0, e.touches[0].clientY - swipe.current.from);
    box.current.style.transform = `translateY(${swipe.current.by}px)`;
  }
  function onTouchEnd() {
    if (!swipe.current) return;
    const { by } = swipe.current;
    swipe.current = null;
    if (by > SWIPE_CLOSE_PX) close();
    else box.current.style.transform = "";
  }

  const options_ = (
    <>
      {options.length === 0 ? <p className="select-empty">{emptyText}</p> : null}
      <div ref={list} id={`${id}-list`} role="listbox" tabIndex={-1} className="listbox" aria-labelledby={`${id}-label`}
        aria-multiselectable={multiple || undefined} aria-activedescendant={count ? `${id}-o${active}` : undefined}
        onKeyDown={onListKey}>
        {options.map((option, index) => (
          <div key={option.value} id={`${id}-o${index}`} role="option" aria-selected={chosen.includes(option.value)}
            className={index === active ? "option active" : "option"} onPointerMove={() => setActive(index)} onClick={() => pick(index)}>
            <span className="option-label">{option.label}</span>
            {chosen.includes(option.value) ? <Icon name="check" size={18} /> : null}
          </div>
        ))}
        {action ? (
          <div id={`${id}-o${options.length}`} role="option" aria-selected="false"
            className={active === options.length ? "option option-action active" : "option option-action"}
            onPointerMove={() => setActive(options.length)} onClick={() => pick(options.length)}>
            {action.label}
          </div>
        ) : null}
      </div>
    </>
  );

  return (
    <div className={wide ? "field field-wide select" : "field select"} ref={root}>
      <label id={`${id}-label`} htmlFor={`${id}-trigger`} className={quietLabel ? "sr-only" : undefined}>{label}</label>
      <button type="button" ref={trigger} id={`${id}-trigger`} className="select-trigger" aria-haspopup="listbox"
        aria-expanded={open} aria-controls={open ? `${id}-list` : undefined} aria-labelledby={`${id}-label ${id}-value`}
        onClick={() => (open ? close() : show())} onKeyDown={onTriggerKey}>
        <span id={`${id}-value`} className={shown ? "select-value" : "select-value placeholder"}>{shown || placeholder}</span>
        <Icon name="down" size={18} />
      </button>
      {hint ? <span className="hint">{hint}</span> : null}
      {open && !phone ? <div className="select-panel" style={style || { visibility: "hidden" }}>{options_}</div> : null}
      {open && phone ? (
        <dialog ref={sheet} className="select-sheet" aria-label={label}
          onClick={(e) => { if (e.target === sheet.current) close(); }}
          onCancel={(e) => { e.preventDefault(); e.stopPropagation(); close(); }}>
          <div ref={box} className="select-sheet-box" onTouchStart={onTouchStart} onTouchMove={onTouchMove}
            onTouchEnd={onTouchEnd} onTouchCancel={onTouchEnd}>
            <div className="select-sheet-head">
              <span className="grab" aria-hidden="true" />
              <span className="label">{label}</span>
              <button type="button" className="btn btn-quiet" onClick={() => close()}>Закрыть</button>
            </div>
            {options_}
          </div>
        </dialog>
      ) : null}
    </div>
  );
}

/** {code: label} → options, optionally with a leading "nothing" entry. */
export const choices = (map, empty) => [
  ...(empty === undefined ? [] : [{ value: "", label: empty }]),
  ...Object.entries(map).map(([value, label]) => ({ value, label })),
];
