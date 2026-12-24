// Arcana: rituals tab, inventory and purchases.
import { useUndone } from "../data/undo.js";
import { OutOfScroll } from "../ui/OutOfScroll.jsx";
import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "../hooks/useApi";
import { adaptRituals } from "../adapters";
import { apiPost } from "../api";
import { T, fs } from "../theme.js";
import { ActionRow, Empty, ErrorBox, Glass, Pill, Sheet } from "../ui/primitives.jsx";
import { Input, SubmitBtn } from "../ui/forms.jsx";
import { BuyItemRow, ListItemSheet, SearchInput } from "../ui/lists.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// ARCANA — RITUALS
// ═══════════════════════════════════════════════════════════════

export function ArRituals({ s, openRitual }) {
  const [seg, setSeg] = useState("rituals"); // rituals | buy | inv
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="page-title">Ритуалы</div>
      <div className="tabrow" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        <Pill s={s} active={seg === "rituals"} onClick={() => setSeg("rituals")}>🕯️ Ритуалы</Pill>
        <Pill s={s} active={seg === "buy"} onClick={() => setSeg("buy")}>🛒 Покупки</Pill>
        <Pill s={s} active={seg === "inv"} onClick={() => setSeg("inv")}>📦 Инвентарь</Pill>
      </div>
      {seg === "rituals" && <ArRitualsList s={s} openRitual={openRitual} />}
      {seg === "buy" && <ArArcanaPurchases s={s} />}
      {seg === "inv" && <ArInventory s={s} />}
    </div>
  );
}

// #45/C: 🛒 Покупки практики — тот же arcana_inventory (list_type=покупки).
// Магазина/цены/приоритета у arcana_inventory нет (нет колонок) — только
// название / категория / заметка / кол-во / срок.
function ArArcanaPurchases({ s }) {
  const { data, loading, error, refetch } = useApi("/api/arcana/purchases");
  const [editItem, setEditItem] = useState(null);
  const [addOpen, setAddOpen] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState({});
  useUndone(() => setOver({}));

  const items = (data?.items || []).map((x) => (x.id in over ? { ...x, done: over[x.id] } : x));
  const active = items.filter((x) => !x.done);
  const done = items.filter((x) => x.done);

  const toggle = async (x) => {
    if (x.done) return;
    setOver((o) => ({ ...o, [x.id]: true }));
    try { await apiPost(`/api/lists/${x.id}/done`, {}); } catch (_) { /* оптимистично */ }
  };
  const add = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      await apiPost("/api/lists", { type: "buy", bot: "arcana", name: name.trim() });
      setName(""); setAddOpen(false); refetch();
    } catch (e) { notify("Не получилось: " + e.message); }
    finally { setBusy(false); }
  };

  return (
    <>
      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <Pill s={s} onClick={() => setAddOpen((v) => !v)}>{addOpen ? "× отмена" : "+ купить"}</Pill>
      </div>
      {addOpen && (
        <div style={{ display: "flex", gap: 8 }}>
          <div style={{ flex: 1 }}><Input s={s} value={name} onChange={setName} placeholder="Что докупить (соль, свечи…)" /></div>
          <SubmitBtn s={s} disabled={!name.trim() || busy} label={busy ? "…" : "Добавить"} onClick={add} />
        </div>
      )}
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && active.length === 0 && done.length === 0 && (
        <Empty s={s} emoji="🛒" title="Список пуст" text="Всё что нужно — уже есть." />
      )}
      {active.map((x) => (
        <BuyItemRow key={x.id} s={s} item={{ ...x, catFull: x.cat, cat: x.cat }} onToggle={toggle} onEdit={setEditItem} />
      ))}
      {done.length > 0 && (
        <div style={{ fontSize: fs(11), color: s.tS, margin: "12px 0 4px" }}>✅ Куплено</div>
      )}
      {done.map((x) => (
        <BuyItemRow key={x.id} s={s} item={{ ...x, catFull: x.cat, cat: x.cat }} onToggle={toggle} onEdit={setEditItem} />
      ))}
      <Sheet s={s} open={!!editItem} onClose={() => setEditItem(null)} title={editItem ? editItem.name : ""}>
        {editItem && (
          <ListItemSheet s={s} item={{ ...editItem, catFull: editItem.cat }} isInv
            onDone={() => { setEditItem(null); refetch(); }} />
        )}
      </Sheet>
    </>
  );
}

function ArRitualsList({ s, openRitual }) {
  const [goal, setGoal] = useState("all");
  const [onlyUnv, setOnlyUnv] = useState(false);  // #153: только непроверенные
  const qs = [];
  if (goal !== "all") qs.push(`goal=${encodeURIComponent(goal)}`);
  if (onlyUnv) qs.push("result=unverified");
  const path = "/api/arcana/rituals" + (qs.length ? `?${qs.join("&")}` : "");
  const { data, loading, error, refetch } = useApi(path, [goal, onlyUnv]);
  const list = loading || error ? [] : adaptRituals(data);
  const counts = data?.counts || {};
  // Цели строим из полного набора, а не из отфильтрованного списка.
  const allData = useApi("/api/arcana/rituals", []);
  const goals = ["all", ...new Set((allData.data?.rituals || []).map((r) => r.goal).filter(Boolean))];

  return (
    <>
      {/* Один тумблер вместо ряда кнопок: показать только те, где итог ещё не отмечен. */}
      {(onlyUnv || counts.unverified > 0) && (
        <div style={{ display: "flex" }}>
          <Pill s={s} active={onlyUnv} onClick={() => setOnlyUnv((v) => !v)}>
            ⏳ Непроверенные{counts.unverified > 0 ? ` · ${counts.unverified}` : ""}
          </Pill>
        </div>
      )}
      {/* Цель ритуала (magical_purpose: 🛡️ Защита / 🧲 Привлечение / …) —
          НЕ финансовые цели (те в Финансах). Показываем ряд, только если
          у ритуалов реально несколько разных целей. */}
      {goals.length > 2 && (
        <div className="tabrow" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          {goals.map((g) => (
            <Pill key={g} s={s} active={goal === g} onClick={() => setGoal(g)}>
              {g === "all" ? "🎯 Любая цель" : g}
            </Pill>
          ))}
        </div>
      )}
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && list.length === 0 && (
        <Empty s={s} emoji="🕯️" title="Ритуалов нет" text="Ничего не запланировано." />
      )}
      {!loading && !error && list.map((r) => (
        <Glass
          key={r.id}
          s={s}
          style={{ padding: "10px 14px", marginBottom: 4 }}
          onClick={() => openRitual({ id: r.id })}
        >
          <div style={{ display: "flex", justifyContent: "space-between" }}>
            <div>
              <div style={{ ...T.h2, color: s.text }}>
                {r.name}
              </div>
              <div style={{ fontSize: fs(10), color: s.tM, marginTop: 3 }}>
                {[r.goal, r.place, r.type, r.date].filter(Boolean).join(" · ")}
              </div>
            </div>
            <span style={{ fontSize: fs(16) }}>{r.result}</span>
          </div>
        </Glass>
      ))}
    </>
  );
}

const ARCANA_INV_CATS = ["🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды", "💳 Прочее"];

export function ArInventory({ s }) {
  const [cat, setCat] = useState("all");
  const [q, setQ] = useState("");
  const [openItem, setOpenItem] = useState(null);
  const [addOpen, setAddOpen] = useState(false);
  const params = [];
  if (cat !== "all") params.push(`cat=${encodeURIComponent(cat)}`);
  if (q) params.push(`q=${encodeURIComponent(q)}`);
  const path = "/api/arcana/inventory" + (params.length ? "?" + params.join("&") : "");
  const { data, loading, error, refetch } = useApi(path, [cat, q]);
  const items = data?.items || [];
  const cats = data?.categories || [];
  const total = cats.reduce((a, c) => a + (c.count || 0), 0);
  const allCats = [{ name: "all", count: total }, ...cats];
  const today = new Date().toISOString().slice(0, 10);

  return (
    <>
      <SearchInput s={s} value={q} onChange={setQ} placeholder="Поиск в инвентаре" />
      <div className="tabrow" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {allCats.map((c) => (
          <Pill key={c.name} s={s} active={cat === c.name} onClick={() => setCat(c.name)}>
            {c.name === "all" ? "Все" : c.name} · {c.count}
          </Pill>
        ))}
      </div>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && items.length === 0 && (
        <Empty
          s={s}
          emoji="📦"
          title="Инвентарь пуст"
          text='Добавляй через бота: «инвентарь: соль 200г»'
        />
      )}
      {items.map((it) => {
        const expSoon = it.expires && it.expires <= today;
        return (
          <Glass
            key={it.id}
            s={s}
            style={{ padding: "10px 14px", marginBottom: 4 }}
            onClick={() => setOpenItem(it)}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: fs(15), flexShrink: 0 }}>
                {(it.cat || "📦").split(" ")[0]}
              </span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: fs(14), color: s.text, fontWeight: 500, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {it.name}
                </div>
                <div style={{ fontSize: fs(10), color: s.tM, marginTop: 2 }}>
                  {it.qty != null && <span>{it.qty} </span>}
                  {it.expires && (
                    <span style={{ color: expSoon ? s.red : s.tM }}>
                      · до {it.expires}
                    </span>
                  )}
                </div>
              </div>
            </div>
          </Glass>
        );
      })}
      {openItem && (
        <InventoryItemSheet
          s={s}
          item={openItem}
          onClose={() => setOpenItem(null)}
          onChanged={() => { setOpenItem(null); refetch(); }}
        />
      )}
      {addOpen && (
        <InventoryAddSheet
          s={s}
          onClose={() => setAddOpen(false)}
          onAdded={() => { setAddOpen(false); refetch(); }}
        />
      )}
      {/* Локальный FAB «+» внутри сегмента инвентаря */}
      <OutOfScroll>
        <div className="column-right"
          onClick={() => setAddOpen(true)}
          style={{
            position: "fixed", right: 18, bottom: 86, zIndex: 9,
            width: 44, height: 44, borderRadius: 22,
            background: s.acc, color: "#fff",
            display: "flex", alignItems: "center", justifyContent: "center",
            fontSize: 22, cursor: "pointer",
            boxShadow: "0 4px 16px rgba(0,0,0,0.35)",
          }}
        >+</div>
      </OutOfScroll>
    </>
  );
}

function InventoryAddSheet({ s, onClose, onAdded }) {
  const [name, setName] = useState("");
  const [cat, setCat] = useState(ARCANA_INV_CATS[0]);
  const [qty, setQty] = useState("");
  const [note, setNote] = useState("");
  const [expires, setExpires] = useState("");
  const [busy, setBusy] = useState(false);
  const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";

  const submit = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      // Используем общий /api/lists POST-эндпоинт (тип=inv, бот=arcana)
      const r = await fetch("/api/lists", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Init-Data": initData,
        },
        body: JSON.stringify({
          type: "inv",
          name: name.trim(),
          cat,
          bot: "arcana",
          qty: qty ? parseFloat(qty) : null,
          note,
          expires: expires || null,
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
          <span className="card-title" style={{ fontSize: 20 }}>📦 Новый айтем</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <Input s={s} value={name} onChange={setName} placeholder="Название (например: соль)" />
          <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {ARCANA_INV_CATS.map((c) => (
              <Pill key={c} s={s} active={cat === c} onClick={() => setCat(c)}>{c}</Pill>
            ))}
          </div>
          <div style={{ fontSize: fs(11), color: s.tS }}>Количество</div>
          <Input s={s} value={qty} onChange={setQty} placeholder="200" type="number" />
          <div style={{ fontSize: fs(11), color: s.tS }}>Заметка</div>
          <Input s={s} value={note} onChange={setNote} placeholder="—" />
          <div style={{ fontSize: fs(11), color: s.tS }}>Срок годности</div>
          <input
            type="date"
            value={expires}
            onChange={(e) => setExpires(e.target.value)}
            style={{
              width: "100%", padding: "10px 12px", borderRadius: 10,
              border: `1px solid ${s.brd}`, background: s.card, color: s.text,
              fontSize: fs(13), outline: "none",
            }}
          />
          <SubmitBtn
            s={s}
            disabled={!name.trim() || busy}
            label={busy ? "Сохраняю..." : "Добавить в инвентарь"}
            onClick={submit}
          />
        </div>
      </div>
    </>
  ), document.body);
}

function InventoryItemSheet({ s, item, onClose, onChanged }) {
  const [mode, setMode] = useState("view"); // view | edit | purchase
  const [name] = useState(item.name);
  const [qty, setQty] = useState(item.qty ?? "");
  const [note, setNote] = useState(item.note || "");
  const [expires, setExpires] = useState(item.expires || "");
  const [price, setPrice] = useState("");
  const [qtyAdded, setQtyAdded] = useState("");
  const [busy, setBusy] = useState(null);
  const purchaseKeyRef = useRef(null);
  const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";

  const call = async (path, method, body, extraHeaders = {}) => {
    const r = await fetch(path, {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": initData,
        ...extraHeaders,
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status);
    return r.json();
  };

  const save = async () => {
    setBusy("save");
    try {
      await call(`/api/arcana/inventory/${item.id}`, "PATCH", {
        qty: qty === "" ? null : parseFloat(qty),
        note,
        expires: expires || "",
      });
      onChanged?.();
    } catch (e) { notify("Не получилось: " + e.message); }
    finally { setBusy(null); }
  };

  const purchase = async () => {
    if (!purchaseKeyRef.current) purchaseKeyRef.current = crypto.randomUUID();
    setBusy("purchase");
    try {
      await call(
        `/api/arcana/inventory/${item.id}/purchase`, "POST",
        { price: parseFloat(price), qty_added: qtyAdded ? parseFloat(qtyAdded) : null },
        { "Idempotency-Key": purchaseKeyRef.current },
      );
      purchaseKeyRef.current = null;
      onChanged?.();
    } catch (e) { notify("Не получилось: " + e.message); }
    finally { setBusy(null); }
  };

  const depleted = async () => {
    if (!confirm("Закончился? Архивировать.")) return;
    setBusy("depleted");
    try {
      const add = confirm("Добавить в Покупки?");
      await call(`/api/arcana/inventory/${item.id}/depleted`, "POST", { add_to_buy: add });
      onChanged?.();
    } catch (e) { notify("Не получилось: " + e.message); }
    finally { setBusy(null); }
  };

  return createPortal((
    <>
      <div className="acc-sheet-overlay" onClick={onClose} />
      <div className="acc-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="acc-grip" />
        <div style={{ ...T.h1, color: s.text, marginBottom: 4 }}>
          {(item.cat || "📦").split(" ")[0]} {name}
        </div>
        {item.cat && (
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 12 }}>{item.cat}</div>
        )}

        {mode === "purchase" ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ fontSize: fs(11), color: s.tS }}>Цена ₽</div>
            <Input s={s} value={price} onChange={setPrice} placeholder="200" type="number" />
            <div style={{ fontSize: fs(11), color: s.tS }}>Количество (приплюсовать к {item.qty ?? 0})</div>
            <Input s={s} value={qtyAdded} onChange={setQtyAdded} placeholder="100" type="number" />
            <SubmitBtn
              s={s}
              disabled={!price || busy}
              label={busy === "purchase" ? "Сохраняю..." : "💰 Записать покупку"}
              onClick={purchase}
            />
            <div onClick={() => setMode("view")} style={{ textAlign: "center", color: s.tS, fontSize: fs(12), padding: "6px", cursor: "pointer" }}>
              ← назад
            </div>
          </div>
        ) : mode === "edit" ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ fontSize: fs(11), color: s.tS }}>Количество</div>
            <Input s={s} value={qty} onChange={setQty} placeholder="200" type="number" />
            <div style={{ fontSize: fs(11), color: s.tS }}>Заметка</div>
            <Input s={s} value={note} onChange={setNote} placeholder="—" />
            <div style={{ fontSize: fs(11), color: s.tS }}>Срок годности</div>
            <input
              type="date"
              value={expires}
              onChange={(e) => setExpires(e.target.value)}
              style={{
                width: "100%", padding: "10px 12px", borderRadius: 10,
                border: `1px solid ${s.brd}`, background: s.card, color: s.text,
                fontSize: fs(13), outline: "none",
              }}
            />
            <SubmitBtn
              s={s}
              disabled={!!busy}
              label={busy === "save" ? "Сохраняю..." : "Сохранить"}
              onClick={save}
            />
            <div onClick={() => setMode("view")} style={{ textAlign: "center", color: s.tS, fontSize: fs(12), padding: "6px", cursor: "pointer" }}>
              ← назад
            </div>
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div style={{ fontSize: fs(13), color: s.text, lineHeight: 1.5 }}>
              {item.qty != null && <div>Количество: <b>{item.qty}</b></div>}
              {item.note && <div>Заметка: {item.note}</div>}
              {item.expires && <div>Срок до: {item.expires}</div>}
            </div>
            <div style={{ height: 8 }} />
            <ActionRow
              s={s}
              icon={<span>💰</span>}
              label="Купила"
              onClick={() => setMode("purchase")}
            />
            <ActionRow
              s={s}
              icon={<span>🗑️</span>}
              label="Закончился"
              onClick={depleted}
              destructive
            />
            <ActionRow
              s={s}
              icon={<span>✏️</span>}
              label="Редактировать"
              onClick={() => setMode("edit")}
            />
          </div>
        )}
      </div>
    </>
  ), document.body);
}
