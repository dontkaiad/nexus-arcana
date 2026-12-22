import React, { useEffect, useId, useRef, useState } from "react";
import { colorHex, itemColors } from "./logic.js";

const PATHS = {
  overview: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  items: "M12 7a2 2 0 1 0-2-2M12 7v2l8 6a1 1 0 0 1-.6 1.8H4.6A1 1 0 0 1 4 15l8-6",
  look: "M4 7h3l10 10h3M4 17h3l3-3M14 10l3-3h3M18 4l3 3-3 3M18 14l3 3-3 3",
  wishlist: "M7 4h10v16l-5-4-5 4z",
  profile: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 20c0-4 4-6 8-6s8 2 8 6",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6L6 18",
  down: "M6 9l6 6 6-6",
  right: "M9 6l6 6-6 6",
  check: "M5 12.5l4.5 4.5L19 7.5",
  filter: "M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4",
  external: "M14 5h5v5M19 5l-8 8M17 14v5H5V7h5",
  trash: "M5 7h14M10 7V5h4v2M7 7l1 13h8l1-13",
  edit: "M5 19h4L19 9l-4-4L5 15zM13 7l4 4",
  swap: "M4 9h13l-3-3M20 15H7l3 3",
  today: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4",
  buy: "M6 8h12l-1 12H7zM9 8V6a3 3 0 0 1 6 0v2",
};

export function Icon({ name, size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  );
}

/** A coloured circle stands in for the photo: `hex` when known, else read from a colour word; a two-tone thing is
 * split in its colours (`colors`), a print of unnamed colours has its own mark; the stripes mean no colour at all. */
export function Dot({ color, hex: given, colors, print = false, size = 26 }) {
  const list = colors?.length ? colors : [given || colorHex(color)].filter(Boolean);
  const background = list.length > 1
    ? `conic-gradient(${list.map((c, n) => `${c} ${(n * 100) / list.length}% ${((n + 1) * 100) / list.length}%`).join(", ")})`
    : list[0];
  const className = list.length ? "dot" : print ? "dot dot-print" : "dot dot-unknown";
  return <span className={className} style={{ width: size, height: size, background: background || undefined }} aria-hidden="true" />;
}

/** The circle of a thing: its colour, its two colours, or the print mark. */
export function ItemDot({ item, size = 26 }) {
  const { colors, print } = itemColors(item);
  return <Dot colors={colors} print={print} size={size} />;
}

/** The item's photo in a list or a card head; the coloured circle while there is none. */
export function Thumb({ item, size = 26, photoSize = size }) {
  if (!item.photo_thumb) return <ItemDot item={item} size={size} />;
  return <img className="thumb" src={item.photo_thumb} alt="" width={photoSize} height={photoSize} loading="lazy" decoding="async" />;
}

/** Shares of colours by number of items; a thin neutral line while there are none. */
export function PaletteBar({ palette, className }) {
  if (!palette?.length) return <div className="palette-empty" aria-hidden="true" />;
  return (
    <div className={className} role="img" aria-label={`Палитра гардероба: ${palette.map((p) => `${p.label} ${p.count}`).join(", ")}`}>
      {palette.map((p) => (
        <span key={p.code || "none"} className={p.hex ? "" : "dot-unknown"}
          style={{ flexGrow: p.count, background: p.hex || undefined }} />
      ))}
    </div>
  );
}

export function PageTitle({ children, over, action }) {
  return (
    <header className="page-title">
      <span className="bar" aria-hidden="true" />
      <div className="page-title-text">
        {over ? <div className="label">{over}</div> : null}
        <h1>{children}</h1>
      </div>
      {action}
    </header>
  );
}

/** The pages of one section, one tap apart: segments under the page title. */
export function SubNav({ label, pages, current }) {
  return (
    <nav className="segments only-narrow" aria-label={label}>
      {pages.map(([code, href, title]) => (
        <a key={code} href={href} aria-current={code === current ? "page" : undefined}>{title}</a>
      ))}
    </nav>
  );
}

export function SectionTitle({ children, aside }) {
  return (
    <div className="section-title">
      <span className="diamond" aria-hidden="true" />
      <h2>{children}</h2>
      {aside}
    </div>
  );
}

export function Empty({ title, children, action }) {
  return (
    <div className="empty">
      <div className="empty-title">{title}</div>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  );
}

export function Field({ label, hint, children, wide }) {
  const id = useId();
  return (
    <div className={wide ? "field field-wide" : "field"}>
      <label htmlFor={id}>{label}</label>
      {React.cloneElement(children, { id })}
      {hint ? <span className="hint">{hint}</span> : null}
    </div>
  );
}

export function ErrorNote({ children }) {
  return children ? <p className="error" role="alert">{children}</p> : null;
}

/** A destructive button that asks once more before acting. */
export function ConfirmButton({ children, confirm, onConfirm, className = "btn btn-quiet", label }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return undefined;
    const timer = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(timer);
  }, [armed]);
  return (
    <button type="button" className={armed ? `${className} armed` : className} aria-label={armed ? undefined : label}
      onClick={() => { if (armed) { setArmed(false); onConfirm(); } else setArmed(true); }}>
      {armed ? confirm : children}
    </button>
  );
}

/** Native <dialog>: focus stays inside, Esc closes, the page behind is inert. */
export function Modal({ title, onClose, children, footer, variant = "form", dismissable = true }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog.open) dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} className={`modal modal-${variant}`} aria-label={title}
      onCancel={(e) => { if (e.target !== ref.current) return; e.preventDefault(); onClose(); }}   // not a nested sheet's
      onClick={(e) => { if (dismissable && e.target === ref.current) onClose(); }}>
      <div className="modal-box">
        <div className="modal-head">
          <div className="label">{title}</div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Закрыть"><Icon name="close" /></button>
        </div>
        <div className="modal-body">{children}</div>
        {footer ? <div className="modal-foot">{footer}</div> : null}
      </div>
    </dialog>
  );
}

export function useMediaQuery(query) {
  const [matched, setMatched] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setMatched(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [query]);
  return matched;
}
