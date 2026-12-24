// List parts used by the Nexus lists and the Arcana inventory.
import { useContext, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { formatRub } from "../adapters";
import { apiGet, apiPatch, apiPost } from "../api";
import { Search, X } from "lucide-react";
import { B, fs } from "../theme.js";
import { Chk, Glass, PillSelect } from "./primitives.jsx";
import { Input, SubmitBtn } from "./forms.jsx";
import { notify } from "../data/notice.js";
import { TitleSlot } from "../shell/titleSlot.js";

// sitterMode: "show" (покупки/чеклист: 🐾 показывать) | "hide" (инвентарь Nexus: 🙈 скрыть) | undefined (экраны Arcana: переключателя нет,
// у них другая таблица, id не совпадают с nexus_lists).
export function ListItemSheet({ s, item, isInv, onDone, sitterMode }) {
  const [name, setName] = useState(item.name || "");
  const [cat, setCat] = useState(item.catFull || "");
  const [note, setNote] = useState(item.note || "");
  const [location, setLocation] = useState(item.location || "");
  const [store, setStore] = useState(item.source || "");
  const [pricePlan, setPricePlan] = useState(item.pricePlan ? String(Math.round(item.pricePlan)) : "");
  const [prio, setPrio] = useState((item.priority || "").split(" ")[0] || "—");
  const [qty, setQty] = useState(item.qty != null ? String(item.qty) : "");
  const [expires, setExpires] = useState((item.expires || "").slice(0, 10));
  const [recurring, setRecurring] = useState(!!item.recurring);
  const [forSitter, setForSitter] = useState(!!item.forSitter);
  const [sitterHidden, setSitterHidden] = useState(!!item.sitterHidden);
  const [cats, setCats] = useState([]);
  const [busy, setBusy] = useState(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let off = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=list");
        if (!off && r?.categories) {
          const list = r.categories.slice();
          if (cat && !list.includes(cat)) list.unshift(cat);
          setCats(list);
        }
      } catch (_) { /* ignore */ }
    })();
    return () => { off = true; };
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const save = async () => {
    if (busy || !name.trim()) return;
    setBusy("save"); setErr("");
    const body = {
      name: name.trim(), category: cat || "", note: note,
      qty: qty ? parseFloat(qty) : 0,
      expires: expires || "",
      recurring,
    };
    if (sitterMode === "hide") body.location = location.trim();
    if (!isInv) {
      body.store = store;
      body.price_plan = pricePlan ? parseInt(pricePlan.replace(/\s/g, ""), 10) : 0;
      body.priority = prio === "—" ? "" : prio;
    }
    try {
      await apiPatch(`/api/lists/${item.id}`, body);
      onDone();
    } catch (e) {
      setErr(e.message || "не получилось");
    } finally { setBusy(null); }
  };

  // «Для ситтера»: пометка ставится сразу (не ждёт «Сохранить»), при ошибке возвращаем прежнее значение.
  const toggleSitter = async (next) => {
    if (busy) return;
    setForSitter(next); setErr("");
    try {
      await apiPost(`/api/lists/${item.id}/sitter`, { for_sitter: next });
    } catch (e) {
      setForSitter(!next); setErr(e.message || "не получилось");
    }
  };
  const toggleHidden = async (next) => {
    if (busy) return;
    setSitterHidden(next); setErr("");
    try {
      await apiPost(`/api/lists/${item.id}/sitter-hidden`, { hidden: next });
    } catch (e) {
      setSitterHidden(!next); setErr(e.message || "не получилось");
    }
  };

  const remove = async () => {
    if (busy || !confirm("Удалить позицию?")) return;
    setBusy("del");
    try {
      await apiPost(`/api/lists/${item.id}/delete`, {});
      onDone();
    } catch (e) { setErr(e.message || "не получилось"); setBusy(null); }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(11), color: s.tS }}>Название</div>
      <Input s={s} value={name} onChange={setName} placeholder="Что" />

      <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
      {cats.length > 0
        ? <PillSelect s={s} value={cat} onChange={setCat} options={cats} />
        : <Input s={s} value={cat} onChange={setCat} placeholder="Продукты" />}

      {!isInv && (
        <>
          <div style={{ fontSize: fs(11), color: s.tS }}>Магазин</div>
          <Input s={s} value={store} onChange={setStore} placeholder="напр. Пятёрочка" />
          <div style={{ display: "flex", gap: 8 }}>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>Цена план, ₽</div>
              <Input s={s} value={pricePlan} onChange={setPricePlan} placeholder="0" type="number" inputMode="numeric" />
            </div>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>Приоритет</div>
              <PillSelect s={s} value={prio} onChange={setPrio} options={["—", "⚪", "🟡", "🔴"]} />
            </div>
          </div>
        </>
      )}

      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>Количество</div>
          <Input s={s} value={qty} onChange={setQty} placeholder="—" type="number" inputMode="numeric" />
        </div>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>Срок годности</div>
          <Input s={s} value={expires} onChange={setExpires} placeholder="дата" type="date" />
        </div>
      </div>

      {sitterMode === "hide" && (
        <>
          <div style={{ fontSize: fs(11), color: s.tS }}>Где лежит (увидит ситтер)</div>
          <Input s={s} value={location} onChange={setLocation} placeholder="напр. верхний ящик комода" />
        </>
      )}

      <div style={{ fontSize: fs(11), color: s.tS }}>Заметка</div>
      <textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={3}
        placeholder="магазин, бренд, детали…"
        style={{
          background: s.card, border: `1px solid ${s.brd}`, borderRadius: 10,
          padding: "10px 12px", color: s.text, fontFamily: B, fontSize: fs(13),
          outline: "none", width: "100%", resize: "vertical",
        }}
      />

      <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: fs(12), color: s.text, cursor: "pointer" }}>
        <input type="checkbox" checked={recurring} onChange={(e) => setRecurring(e.target.checked)} />
        Повторяющаяся
      </label>

      {sitterMode === "show" && (
        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: fs(12), color: s.text, cursor: "pointer" }}>
          <input type="checkbox" checked={forSitter} onChange={(e) => toggleSitter(e.target.checked)} />
          Показывать ситтеру
        </label>
      )}
      {sitterMode === "hide" && (
        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: fs(12), color: s.text, cursor: "pointer" }}>
          <input type="checkbox" checked={sitterHidden} onChange={(e) => toggleHidden(e.target.checked)} />
          Скрыть от ситтера
        </label>
      )}

      {err && <div style={{ fontSize: fs(12), color: s.red }}>{err}</div>}

      <SubmitBtn s={s} disabled={!name.trim() || !!busy} label={busy === "save" ? "Сохраняю..." : "Сохранить"} onClick={save} />
      <div
        onClick={remove}
        style={{
          textAlign: "center", padding: "10px", borderRadius: 10, fontSize: fs(13), fontWeight: 500,
          background: `${s.red}1f`, border: `1px solid ${s.red}55`, color: s.red,
          cursor: busy ? "not-allowed" : "pointer",
        }}
      >{busy === "del" ? "…" : "Удалить"}</div>
    </div>
  );
}

export function BuyItemRow({ s, item: x, onToggle, onEdit }) {
  return (
    <Glass
      s={s}
      style={{
        padding: "10px 14px", marginBottom: 4, opacity: x.done ? 0.5 : 1,
        cursor: onEdit ? "pointer" : "default",
      }}
      onClick={onEdit ? () => onEdit(x) : undefined}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <span onClick={(e) => { e.stopPropagation(); onToggle(x); }} style={{ display: "inline-flex", cursor: "pointer" }}>
          <Chk s={s} done={x.done} />
        </span>
        <span style={{
          flex: 1, minWidth: 0,
          fontSize: fs(16), color: s.text, fontWeight: 500,
          wordBreak: "break-word",
          textDecoration: x.done ? "line-through" : "none",
        }}>
          {x.name}
        </span>
        {x.priority && (
          <span title={x.priority} style={{
            width: 8, height: 8, borderRadius: 4, flexShrink: 0,
            background: x.priority.startsWith("🔴") ? "#ef4444"
              : x.priority.startsWith("🟡") ? "#eab308"
              : "#94a3b8",
          }} />
        )}
        {x.cat && (
          <span title={x.cat} style={{
            flexShrink: 0, width: 28, height: 28, borderRadius: 8,
            display: "flex", alignItems: "center", justifyContent: "center",
            fontSize: fs(14), background: `${s.acc}22`,
          }}>
            {String(x.cat).split(" ")[0]}
          </span>
        )}
      </div>
      {(x.pricePlan || x.source || x.note || (x.done && x.price)) && (
        <div style={{
          marginTop: 4, marginLeft: 26,
          fontSize: fs(12), color: s.tS,
          display: "flex", flexWrap: "wrap", gap: 6,
        }}>
          {x.pricePlan && (
            <span style={{ color: s.acc, fontWeight: 500 }}>
              {formatRub(x.pricePlan)}₽
            </span>
          )}
          {x.source && <span>· {x.source}</span>}
          {x.done && x.price && x.price !== x.pricePlan && (
            <span style={{ color: s.tM }}>· факт {formatRub(x.price)}₽</span>
          )}
          {x.note && (
            <span style={{ fontStyle: "italic", opacity: 0.75, flexBasis: "100%" }}>
              {x.note}
            </span>
          )}
        </div>
      )}
    </Glass>
  );
}

export function SearchInput({ s, value, onChange, placeholder }) {
  const slot = useContext(TitleSlot);
  const [open, setOpen] = useState(false);
  const shown = !slot || open || !!value;
  const button = slot && createPortal(
    <button type="button" className="title-act" aria-label={placeholder} aria-pressed={shown}
      onClick={() => { setOpen(!shown); if (shown) onChange(""); }}>
      {shown ? <X size={fs(19)} /> : <Search size={fs(19)} />}
    </button>, slot);
  if (!shown) return button;
  return (<>
    {button}
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 8,
        background: s.card,
        borderRadius: 12,
        border: `1px solid ${s.brd}`,
        padding: "8px 12px",
      }}
    >
      <Search size={fs(14)} color={s.tS} />
      <input
        autoFocus={!!slot}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        style={{
          flex: 1,
          background: "transparent",
          border: "none",
          outline: "none",
          color: s.text,
          fontFamily: B,
          fontSize: fs(13),
        }}
      />
    </div>
  </>);
}

export function ChecklistAddSheet({ s, group, onClose, onAdded }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";

  const submit = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      const r = await fetch("/api/lists", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Init-Data": initData,
        },
        body: JSON.stringify({
          type: "check",
          name: name.trim(),
          group,
        }),
      });
      if (!r.ok) {
        const err = await r.json().catch(() => ({}));
        notify("Не получилось: " + (err.detail || r.status));
        return;
      }
      onAdded?.();
    } catch (e) { notify("Ошибка: " + e.message); }
    finally { setBusy(false); }
  };

  return createPortal((
    <>
      <div className="acc-sheet-overlay" onClick={onClose} />
      <div className="acc-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="acc-grip" />
        <div className="card-h">
          <span className="card-title" style={{ fontSize: 20 }}>Новый пункт</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ fontSize: fs(11), color: s.tS }}>Чеклист</div>
          <Glass s={s} style={{ padding: "8px 12px" }}>
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>{group}</div>
          </Glass>
          <Input s={s} value={name} onChange={setName} placeholder="Что добавить" />
          <SubmitBtn
            s={s}
            disabled={!name.trim() || busy}
            label={busy ? "Сохраняю..." : "Добавить"}
            onClick={submit}
          />
        </div>
      </div>
    </>
  ), document.body);
}
