import React, { useState } from "react";
import { api } from "./api.js";
import { shortageText, targetCandidates, targetLabel, targetNotes } from "./logic.js";
import Select from "./Select.jsx";
import { ErrorNote, Icon } from "./ui.jsx";

/** A wardrobe target: what was counted towards it and what is still to be bought. The owner counts a thing by
 *  hand or takes it out; a hand link wins over the import. `onEdit` adds the button that opens the target's editor.
 *  Its note stays folded until asked for. */
export default function Target({ target, items, changed, onOpen, onEdit }) {
  const [error, setError] = useState("");
  const [notesOpen, setNotesOpen] = useState(false);
  const notes = targetNotes(target);
  const candidates = targetCandidates(target, items);
  const path = (id) => `/targets/${target.id}/items/${id}`;
  async function run(call) {
    setError("");
    try { await call(); await changed(); } catch (err) { setError(err.message); }
  }
  const takeOut = (thing) => (
    <button type="button" className="icon-btn" aria-label={`Не засчитывать «${thing.name}»`}
      onClick={() => run(() => api(path(thing.id), { method: "DELETE" }))}>
      <Icon name="close" size={18} />
    </button>
  );
  return (
    <div className="target">
      <span className="grow min0">
        <span className="line-name">{targetLabel(target)}</span>
        {target.counted.length ? <span className="line-sub">засчитано:</span> : null}
        {target.counted.map((i) => (
          <span className="analog-row" key={i.id}>
            <button type="button" className="tag tag-accent" onClick={() => onOpen(i.id)}>{i.qty > 1 ? `${i.name} ×${i.qty}` : i.name}</button>
            {takeOut(i)}
          </span>
        ))}
        {target.buy.map((i) => (
          <span className="analog-row" key={i.id}>
            <button type="button" className="more buy" onClick={() => onOpen(i.id)}>
              купить: {i.purchase_no ? `№ ${i.purchase_no} · ` : ""}{i.name}
            </button>
            {takeOut(i)}
          </span>
        ))}
        {candidates.length ? (
          <Select label={`Засчитать в «${targetLabel(target)}»`} quietLabel value="" placeholder="+ засчитать вещь…"
            options={candidates.map((i) => ({ value: String(i.id), label: i.state === "wishlist" ? `${i.name} · вишлист` : i.name }))}
            onChange={(id) => run(() => api(path(id), { method: "PUT" }))} />
        ) : null}
        {notes.length ? (
          <button type="button" className="more note-toggle" aria-expanded={notesOpen} onClick={() => setNotesOpen(!notesOpen)}>
            <Icon name={notesOpen ? "down" : "right"} size={16} /> заметка
          </button>
        ) : null}
        {notesOpen ? notes.map((note) => <span className="line-sub prewrap" key={note}>{note}</span>) : null}
        <ErrorNote>{error}</ErrorNote>
      </span>
      <span className="badge nowrap">{shortageText(target)}</span>
      {onEdit ? (
        <button type="button" className="icon-btn" aria-label={`Править «${targetLabel(target)}»`} onClick={() => onEdit(target)}>
          <Icon name="edit" size={18} />
        </button>
      ) : null}
    </div>
  );
}
