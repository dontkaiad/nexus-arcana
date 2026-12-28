// Nexus: lists tab.
import { catName, plain } from '../shell/logic.js'
import { useUndone } from "../data/undo.js";
import { Icon } from "../shell/Brain.jsx";
import { OutOfScroll } from "../ui/OutOfScroll.jsx";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptLists, adaptListsSummary, adaptTasks, formatRub } from "../adapters";
import { apiPatch, apiPost } from "../api";
import { T, fs } from "../theme.js";
import { groupByCat, groupByField } from "../helpers.js";
import { Chk, Empty, ErrorBox, Glass, Pill, Sheet } from "../ui/primitives.jsx";
import { ChecklistAddSheet, SearchInput } from "../ui/lists.jsx";
import { useBackLayer } from "../shell/layers.js";
import { useWide } from "../shell/useWide.js";
import { ItemList } from "./ItemList.jsx";
import { ThingCard } from "./ThingCard.jsx";
import { forget, overlay, usePending, write } from "../data/pending.js";
import { Skeleton } from "../ui/primitives.jsx";
import { readAt } from "../shell/readAt.js";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// NEXUS — LISTS
// ═══════════════════════════════════════════════════════════════

const PRIO_WORDS = { "🔴": "Срочно", "🟡": "Важно" };
const Prio = ({ prio }) => (PRIO_WORDS[prio] ? <small style={{ flexShrink: 0 }}>{PRIO_WORDS[prio]}</small> : null);

// the apps whose things stand in these lists without being kept here
const GUEST_APPS = {
  atelier: { done: "Куплено, в Ателье отмечено", silent: "Ателье не отвечает", kept: "вещи", unseen: "вещей оттуда пока не видно", changed: "Не вернула: вещь в Ателье уже меняли" },
  cats: { done: "Куплено, у котов отмечено", silent: "Котоприложение не отвечает", kept: "покупки", unseen: "покупок оттуда пока не видно", changed: "Не вернула: запись у котов уже меняли" },
};

export function NxLists({ s, initialTab = "buy" }) {
  const [tab, setTab] = useState(initialTab);
  const [q, setQ] = useState("");
  const [selectedChecklist, setSelectedChecklist] = useState(null);
  const [checklistAddOpen, setChecklistAddOpen] = useState(false);
  const checkoutKeysRef = useRef({});
  const qEnc = encodeURIComponent(q || "");
  const path = q ? `/api/lists?type=${tab}&q=${qEnc}` : `/api/lists?type=${tab}`;
  const { data: fresh, loading: first, error, refetch } = useApi(path, [tab, q]);
  // what was shown stays while another search of the same tab is on its way: rows are never replaced by «loading»
  const last = useRef(null);
  if (fresh) last.current = { tab, data: fresh };
  const data = fresh || (!error && last.current?.tab === tab ? last.current.data : null);
  const loading = first && !data;
  const apiItems = data ? adaptLists(data) : [];
  const summary = data ? adaptListsSummary(data) : null;
  // what she has in the Atelier stands in the Inventory too, and what is to be bought there and for the cats among the
  // purchases; it is read in those apps, nothing of it is kept in the lists
  const { data: atelier, refetch: refetchAtelier } = useApi({ inv: "/api/shell/atelier/things", buy: "/api/shell/atelier/to-buy" }[tab] || null, [tab]);
  const { data: cats, refetch: refetchCats } = useApi(tab === "buy" ? "/api/shell/cats/to-buy" : null, [tab]);
  const [bought, setBought] = useState([]);           // ticked off and not read back yet
  const needle = q.trim().toLowerCase();
  const theirs = tab === "check" ? [] : [...(atelier?.items || []), ...((tab === "buy" && cats?.items) || [])];
  const guests = theirs.filter((x) => !bought.includes(x.id) && `${x.name} ${x.about}`.toLowerCase().includes(needle)).map((x) => ({ ...x, catFull: x.shelf }));

  // wave8.47: для Чеклиста подтягиваем задачи, чтобы отрисовать шапку секции
  // как карточку родительской задачи (cat справа + prio + дата снизу).
  const tasksPath = tab === "check" ? "/api/tasks?filter=all" : null;
  const { data: tasksData } = useApi(tasksPath, [tab]);
  const parentByTitle = useMemo(() => {
    if (!tasksData) return {};
    const map = {};
    for (const t of adaptTasks(tasksData)) {
      // of two with one name the open one: a deleted twin must not stand for it
      if (t.title && (!map[t.title] || !(t.done || t.status === "cancelled"))) map[t.title] = t;
    }
    return map;
  }, [tasksData]);

  const pending = usePending();   // pressed here and not yet read back: shown over the server's rows
  // Выполненные пункты (Покупки/Чеклист) скрыты из основного вида — доступны
  // в свёрнутой секции "Куплено/Выполнено (N)" внизу списка.
  const [showDone, setShowDone] = useState(false);
  const [editItem, setEditItem] = useState(null);  // #45: карточка → детали/правка
  const [sitterPreview, setSitterPreview] = useState(false);  // «что видит ситтер»
  useEffect(() => { setSelectedChecklist(null); setShowDone(false); setEditItem(null); }, [tab]);
  useUndone(forget);

  const items = apiItems.map((x) => overlay(x, pending));

  // on the computer the opened thing stands beside the list, on the phone it is a sheet
  const wide = useWide();
  const beside = wide && !!editItem;
  useBackLayer(beside, () => setEditItem(null));
  const opened = editItem && (items.find((x) => x.id === editItem.id) || editItem);
  const editor = opened && (
    <ThingCard key={opened.id} item={opened} kind={tab} onSaved={refetch} row={pending.get(opened.id)} onGone={() => setEditItem(null)} />
  );

  const toggleDone = (item) => {
    if (item.done) return; // повторного снятия нет в API, и второе нажатие ничего не шлёт
    // Stable key per item for the duration of one checkout attempt; reset on success only
    if (!checkoutKeysRef.current[item.id]) {
      checkoutKeysRef.current[item.id] = crypto.randomUUID();
    }
    const idempotencyKey = checkoutKeysRef.current[item.id];
    write(item.id, { done: true }, async () => {
      // покупку закрывает /checkout — он создаёт расход, если есть pricePlan; остальное /done без денег
      if (tab === "buy") await apiPost(`/api/lists/${item.id}/checkout`, item.pricePlan ? { price: item.pricePlan } : {}, { idempotencyKey });
      else await apiPost(`/api/lists/${item.id}/done`);
      delete checkoutKeysRef.current[item.id];
    }, refetch);
  };

  const buy = async (x) => {
    const [module, number] = x.id.split("-");
    const app = GUEST_APPS[module];
    const reread = module === "cats" ? refetchCats : refetchAtelier;
    setBought((ids) => [...ids, x.id]);
    const back = () => setBought((ids) => ids.filter((id) => id !== x.id));
    try {
      const { undo_id } = await apiPost(`/api/shell/${module}/bought`, { item_id: Number(number), wish: x.wish }, { quiet: true });
      const undo = async () => {
        try {
          const { outcome } = await apiPost(`/api/shell/${module}/bought/undo`, { undo_id }, { quiet: true });
          if (outcome !== "undone") notify(app.changed);
        } catch { notify(`${app.silent}, не вернула`); }
        await reread();
        back();
      };
      notify(`${app.done}: ${x.name}`, undo_id ? undo : undefined, undo_id ? { label: "Вернуть", ms: 10000 } : undefined);
    } catch { back(); notify(`${app.silent}, не отметила`, () => buy(x)); }
  };

  const rename = (item, name) => write(item.id, { name }, () => apiPatch(`/api/lists/${item.id}`, { name }), refetch);

  const emptyText = (
    tab === "buy" ? "Списков пока нет" :
    tab === "check" ? "Нет активных чеклистов" :
    "Инвентарь пуст"
  );

  // ── Чеклист, уровень 2: один выбранный список
  const checklistGroups = tab === "check" ? groupByField(items, "group") : [];
  const selectedGroup = selectedChecklist
    ? checklistGroups.find(([title]) => title === selectedChecklist)
    : null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="page-title">Списки</div>
      <div className={beside ? "split" : ""}>
      <div style={{ display: "flex", flexDirection: "column", gap: 10, minWidth: 0 }}>
      {!selectedGroup && initialTab !== "inv" && (
        <div className="tabrow" style={{ display: "flex", gap: 6 }}>
          {[
            ["buy", "Покупки", "cart"],
            ["check", "Чеклист", "chk"],
          ].map(([k, l, icon]) => (
            <Pill key={k} s={s} active={tab === k} onClick={() => setTab(k)}>
              <Icon name={icon} />{l}
            </Pill>
          ))}
          <Pill s={s} active={false} onClick={() => setSitterPreview(true)}><Icon name="eye" />Ситтер</Pill>
        </div>
      )}
      <SearchInput s={s} value={q} onChange={setQ} placeholder="Поиск" />
      {loading && <Skeleton />}
      {!data && error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {data && items.length + guests.length === 0 && (
        <Glass s={s} style={{ padding: "24px 14px", textAlign: "center" }}>
          <div style={{ fontSize: fs(14), color: s.text }}>{emptyText}</div>
        </Glass>
      )}

      {/* ─── Чеклист, уровень 2: выбранный чеклист ─────────────────── */}
      {data && tab === "check" && selectedGroup && (() => {
        const [title, group] = selectedGroup;
        const task = parentByTitle[title];
        const total = group.length;
        const activeItems = group.filter((x) => !x.done);
        const doneItems = group.filter((x) => x.done);
        const allDone = total > 0 && doneItems.length === total;
        return (
          <>
            <ChecklistHeader s={s} title={title} task={task} large
              onBack={() => setSelectedChecklist(null)}
              sitterOn={group.length > 0 && group.every((x) => x.forSitter)}
              onSitterToggle={async () => {
                const next = !(group.length > 0 && group.every((x) => x.forSitter));
                try { await apiPost("/api/lists/sitter-group", { group: title, for_sitter: next }); refetch(); }
                catch (_) { /* пометка не поменялась — состояние перечитается при следующем открытии */ }
              }} />
            {allDone ? (
              <Glass s={s} style={{ padding: "24px 14px", textAlign: "center" }}>
                <div style={{ fontSize: fs(14), color: s.text }}>всё закрыто</div>
              </Glass>
            ) : activeItems.map((x) => (
              <ChecklistItemRow key={x.id} s={s} item={x} onToggle={toggleDone} />
            ))}
            {!allDone && doneItems.length > 0 && (
              <DoneSection s={s} label="Выполнено" count={doneItems.length}
                open={showDone} onToggle={() => setShowDone(!showDone)}>
                {doneItems.map((x) => (
                  <ChecklistItemRow key={x.id} s={s} item={x} onToggle={toggleDone} />
                ))}
              </DoneSection>
            )}
            {/* Локальный FAB «+» для чеклиста уровня 2:
                prefill type=check + group=title (issue #12). */}
            <OutOfScroll>
              <div className="column-right"
                onClick={() => setChecklistAddOpen(true)}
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
            {checklistAddOpen && (
              <ChecklistAddSheet
                s={s}
                group={title}
                onClose={() => setChecklistAddOpen(false)}
                onAdded={() => { setChecklistAddOpen(false); refetch(); }}
              />
            )}
          </>
        );
      })()}

      {/* ─── Чеклист, уровень 1: список чеклистов ─────────────────── */}
      {data && tab === "check" && !selectedGroup && checklistGroups.map(([title, group]) => {
        if (!title) {
          // items без группы — рендерим как обычные строки без заголовка
          const activeItems = group.filter((x) => !x.done);
          const doneItems = group.filter((x) => x.done);
          return (
            <React.Fragment key="_no_group">
              {activeItems.map((x) => (
                <ChecklistItemRow key={x.id} s={s} item={x} onToggle={toggleDone} />
              ))}
              {doneItems.length > 0 && (
                <DoneSection s={s} label="Выполнено" count={doneItems.length}
                  open={showDone} onToggle={() => setShowDone(!showDone)}>
                  {doneItems.map((x) => (
                    <ChecklistItemRow key={x.id} s={s} item={x} onToggle={toggleDone} />
                  ))}
                </DoneSection>
              )}
            </React.Fragment>
          );
        }
        const total = group.length;
        const doneCount = group.filter((x) => x.done).length;
        const pct = total > 0 ? Math.round((doneCount / total) * 100) : 0;
        const task = parentByTitle[title];
        return (
          <Glass
            key={title} s={s}
            style={{ padding: "12px 14px", cursor: "pointer" }}
            onClick={() => setSelectedChecklist(title)}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="list-group-h" style={{
                flex: 1, minWidth: 0, margin: 0,
                wordBreak: "break-word",
              }}>
                {title}
              </span>
              {task?.cat && (
                <span style={{
                  display: "inline-flex", alignItems: "center",
                  padding: "3px 9px", borderRadius: 10,
                  fontSize: fs(13), background: `${s.acc}33`, color: s.text, fontWeight: 500,
                  flexShrink: 0, whiteSpace: "nowrap",
                }}>
                  {catName(task.cat)}
                </span>
              )}
              <Prio prio={task?.prio} />
            </div>
            {(task?.date || task?.time || task?.rpt) && (
              <div style={{
                fontSize: fs(13), color: task?.status === "overdue" ? s.red : s.tS,
                marginTop: 4, display: "flex", gap: 8, flexWrap: "wrap",
              }}>
                {[task?.date, task?.time, plain(task?.rpt)].filter(Boolean).map((p, i) => <span key={i}>{p}</span>)}
              </div>
            )}
            <div style={{
              display: "flex", justifyContent: "space-between", alignItems: "center",
              marginTop: 8, fontSize: fs(11), color: s.tS,
            }}>
              <span>{doneCount}/{total} пунктов</span>
              <span style={{ opacity: 0.6 }}>›</span>
            </div>
            <div style={{
              marginTop: 4, height: 2, borderRadius: 1, background: `${s.brd}`,
              overflow: "hidden",
            }}>
              <div style={{
                width: `${pct}%`, height: "100%",
                background: s.acc, transition: "width 0.3s",
              }} />
            </div>
          </Glass>
        );
      })}

      {/* ─── Покупки ──────────────────────────────────────────────── */}
      {data && tab === "buy" && summary && (summary.planTotal > 0 || summary.actualTotal > 0) && (
        <Glass s={s} style={{ padding: "10px 14px", marginBottom: 6 }}>
          <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
            {summary.planTotal > 0 && (
              <span style={{ fontSize: fs(13), color: s.text }}>
                План: <b>{formatRub(summary.planTotal)}₽</b>
              </span>
            )}
            {summary.actualTotal > 0 && (
              <span style={{ fontSize: fs(13), color: s.tS }}>
                Куплено: {formatRub(summary.actualTotal)}₽ ({summary.countDone}/{summary.countTotal})
              </span>
            )}
          </div>
        </Glass>
      )}
      {data && [["atelier", atelier], ["cats", tab === "buy" ? cats : null]].map(([module, seen]) => seen && !seen.available && (
        <p key={module} className="empty">{GUEST_APPS[module].silent}{seen.generated_at ? `, ${GUEST_APPS[module].kept} на ${readAt(seen.generated_at)}` : `, ${GUEST_APPS[module].unseen}`}</p>
      ))}
      {data && tab !== "check" && items.length + guests.length > 0 && (
        <ItemList key={tab} items={[...items, ...guests]} kind={tab} pending={pending} selected={editItem?.id} onToggle={toggleDone} onOpen={setEditItem} onRename={rename} onBuy={tab === "buy" ? buy : undefined} />
      )}
      </div>
      {beside && (
        <section className="glass card panel" aria-label={opened.name}>
          <div className="top"><h2>{opened.name}</h2><button type="button" className="x" aria-label="Закрыть" onClick={() => setEditItem(null)}>×</button></div>
          {editor}
        </section>
      )}
      </div>

      <Sheet s={s} open={sitterPreview} onClose={() => { setSitterPreview(false); refetch(); }} title="Что видит ситтер">
        {sitterPreview && <SitterPreview s={s} />}
      </Sheet>
      {/* #45: детали позиции — магазин / заметка / категория / срок и т.д. */}
      <Sheet
        s={s}
        open={!wide && !!editItem}
        onClose={() => setEditItem(null)}
        title={opened ? opened.name : ""}
      >
        {!wide && editor}
      </Sheet>
    </div>
  );
}

// «Что видит ситтер»: ровно то, что отдаёт GET /api/sitter/lists (тем же кодом), + 🙈 у пунктов инвентаря.
function SitterPreview({ s }) {
  const { data, loading, error, refetch } = useApi("/api/lists/sitter-preview");
  const [busyId, setBusyId] = useState(null);
  const [err, setErr] = useState("");
  const hide = async (id) => {
    if (busyId) return;
    setBusyId(id); setErr("");
    try { await apiPost(`/api/lists/${id}/sitter-hidden`, { hidden: true }); refetch(); }
    catch (e) { setErr(e.message || "не получилось"); }
    finally { setBusyId(null); }
  };
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const lists = data?.lists || [];
  const inv = data?.inventory || [];
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(12), color: s.tS }}>
        Покупки и чеклисты — по значку кота, инвентарь виден по умолчанию (скрыть: перечёркнутый глаз).
        Всего: списки {data?.count ?? 0}, инвентарь {data?.inventory_count ?? 0}.
      </div>
      {err && <div style={{ fontSize: fs(12), color: s.red }}>{err}</div>}
      {lists.length === 0 && inv.length === 0 && <Empty s={s} text="Ситтер пока ничего не видит" />}
      {lists.map((l, i) => (
        <div key={`l${i}`}>
          <div className="list-group-h">{l.name || "Список"}</div>
          {l.items.map((x, j) => (
            <div key={j} style={{ fontSize: fs(13), padding: "3px 0" }}>
              {x.done ? "✓ " : ""}{x.name}{x.quantity != null ? ` × ${x.quantity}` : ""}
              {x.note ? <span style={{ color: s.tS }}> — {x.note}</span> : null}
            </div>
          ))}
        </div>
      ))}
      {inv.map((c, i) => (
        <div key={`c${i}`}>
          <div className="list-group-h">{catName(c.category) || "Без категории"}</div>
          {c.items.map((x) => (
            <div key={x.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: fs(13), padding: "3px 0" }}>
              <span style={{ flex: 1, minWidth: 0, wordBreak: "break-word" }}>
                {x.name}{x.quantity != null ? ` × ${x.quantity}` : ""}
                {x.note ? <span style={{ color: s.tS }}> — {x.note}</span> : null}
              </span>
              <span
                onClick={() => hide(x.id)}
                role="button"
                aria-label="Скрыть от ситтера"
                style={{ cursor: busyId ? "not-allowed" : "pointer", opacity: busyId === x.id ? 0.4 : 1, padding: "2px 6px" }}
              ><Icon name="eyeoff" /></span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

function ChecklistHeader({ s, title, task, large, onBack, sitterOn, onSitterToggle }) {
  const cat = task?.cat || "";
  const prio = task?.prio || null;
  const overdue = task?.status === "overdue";
  return (
    <div style={{ padding: "4px 0 6px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        {onBack && (
          <span
            onClick={onBack}
            style={{
              cursor: "pointer", display: "inline-flex", alignItems: "center",
              padding: 4, marginLeft: -4, color: s.tS,
            }}
            aria-label="Назад"
          >‹</span>
        )}
        <span className={`list-group-h${large ? " lg" : ""}`} style={{
          flex: 1, minWidth: 0, margin: 0,
          wordBreak: "break-word",
        }}>
          {title}
        </span>
        {cat && (
          <span style={{
            display: "inline-flex", alignItems: "center",
            padding: "3px 9px", borderRadius: 10,
            fontSize: fs(13), background: `${s.acc}33`, color: s.text, fontWeight: 500,
            flexShrink: 0, whiteSpace: "nowrap",
          }}>
            {catName(cat)}
          </span>
        )}
        <Prio prio={prio} />
        {onSitterToggle && (
          <span
            onClick={onSitterToggle}
            role="switch"
            aria-checked={!!sitterOn}
            aria-label="Показывать ситтеру"
            title={sitterOn ? "Ситтер видит этот список" : "Показать список ситтеру"}
            style={{
              cursor: "pointer", flexShrink: 0, padding: "3px 9px", borderRadius: 10, fontSize: fs(13),
              background: sitterOn ? `${s.acc}55` : "transparent", border: `1px solid ${sitterOn ? s.acc : s.brd}`,
              opacity: sitterOn ? 1 : 0.6,
            }}
          ><Icon name="cat" /></span>
        )}
      </div>
      {/* #61: формат даты как в Задачах. */}
      {(task?.date || task?.time || task?.rpt) && (
        <div style={{
          fontSize: fs(13), color: overdue ? s.red : s.tS,
          marginTop: 4, marginLeft: onBack ? 16 : 0,
          display: "flex", gap: 8, flexWrap: "wrap",
        }}>
          {task?.date && (
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <Icon name="cal" /><span>{task.date}{task?.time ? ` ${task.time}` : ""}{task?.time && task?.timeOrigin ? ` (${task.timeOrigin})` : ""}</span>
            </span>
          )}
          {task?.rpt && <span>{plain(task.rpt)}</span>}
        </div>
      )}
    </div>
  );
}

// Свёрнутая по умолчанию секция для выполненных пунктов списка (Покупки/
// Чеклист) — прячет их из основного вида, не теряя историю (тот же принцип,
// что «Закрытые» долги/цели во вкладке Финансов, но сворачиваемая).
export function DoneSection({ s, label, count, open, onToggle, children }) {
  return (
    <div style={{ marginTop: 6 }}>
      <div
        className="glass"
        onClick={onToggle}
        style={{
          marginBottom: 6, color: s.text,
          display: "flex", justifyContent: "space-between", alignItems: "center",
          padding: "10px 14px", cursor: "pointer",
          fontSize: fs(13), fontWeight: 500,
        }}
      >
        <span><Icon name="chk" /> {label} ({count})</span>
        <span>{open ? "▾" : "▸"}</span>
      </div>
      {open && children}
    </div>
  );
}

function ChecklistItemRow({ s, item, onToggle }) {
  // #47: показываем pricePlan / source / note для checklist/inventory items,
  // если они есть. Раньше эти поля рендерились только в Покупках.
  const hasMeta = item.pricePlan || item.source || item.note || (item.done && item.price);
  return (
    <Glass
      s={s}
      style={{
        padding: "10px 14px", marginBottom: 4, opacity: item.done ? 0.5 : 1,
        cursor: "pointer",
      }}
      onClick={() => onToggle(item)}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <Chk s={s} done={item.done} />
        <span style={{
          flex: 1, minWidth: 0,
          fontSize: fs(16), color: s.text, fontWeight: 500,
          wordBreak: "break-word",
          textDecoration: item.done ? "line-through" : "none",
        }}>
          {item.name}
        </span>
        {item.cat && (
          <span style={{
            display: "inline-flex", alignItems: "center",
            padding: "3px 9px", borderRadius: 10,
            fontSize: fs(13), background: `${s.acc}33`, color: s.text, fontWeight: 500,
            flexShrink: 0, whiteSpace: "nowrap",
          }}>
            {catName(item.cat)}
          </span>
        )}
      </div>
      {hasMeta && (
        <div style={{
          marginTop: 4, marginLeft: 26,
          fontSize: fs(12), color: s.tS,
          display: "flex", flexWrap: "wrap", gap: 6,
        }}>
          {item.pricePlan && (
            <span style={{ color: s.acc, fontWeight: 500 }}>
              {formatRub(item.pricePlan)}₽
            </span>
          )}
          {item.source && <span>· {item.source}</span>}
          {item.done && item.price && item.price !== item.pricePlan && (
            <span style={{ color: s.tM }}>· факт {formatRub(item.price)}₽</span>
          )}
          {item.note && (
            <span style={{ fontStyle: "italic", opacity: 0.75, flexBasis: "100%" }}>
              {item.note}
            </span>
          )}
        </div>
      )}
    </Glass>
  );
}
