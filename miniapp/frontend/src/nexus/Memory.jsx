// Nexus: memory tab.
import { plain } from '../shell/logic.js'
import { useState } from "react";
import { useBackLayer } from "../shell/layers.js";
import { createPortal } from "react-dom";
import { useApi } from "../hooks/useApi";
import { adaptMemory } from "../adapters";
import { apiDelete, apiPatch, apiPost } from "../api";
import { usePending, write } from "../data/pending.js";
import { SaveMark } from "../shell/SaveMark.jsx";
import PeopleTab from "../people/PeopleTab.jsx";
import ImportReview from "../people/ImportReview.jsx";
import RepeatCards from "../people/RepeatCards.jsx";
import PersonCard from "../people/PersonCard.jsx";
import { Icon } from "../shell/Brain.jsx";
import CatsTab from "../cats/CatsTab.jsx";
import Assistants from "./Assistants.jsx";
import { provenanceLine } from "../people/ui.js";
import { ChevronRight, EyeOff, RotateCcw, Trash2 } from "lucide-react";
import { B, fs } from "../theme.js";
import { Empty, ErrorBox, Glass, Pill, SectionLabel, Sheet } from "../ui/primitives.jsx";
import { SearchInput } from "../ui/lists.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// NEXUS — MEMORY
// ═══════════════════════════════════════════════════════════════

const SECTION_ICON = { me: "user", people: "ppl", cats: "cat", misc: "pin" };

export function NxMemory({ s, openAdhd, openClientFromPeople }) {
  const [cat, setCat] = useState("all");
  const [q, setQ] = useState("");
  const [deletingId, setDeletingId] = useState(null);
  const [missed, setMissed] = useState(null);       // the question marked «не то»
  const pending = usePending();
  const [expandedId, setExpandedId] = useState(null);
  const [showInactive, setShowInactive] = useState(false);
  const [peopleOpen, setPeopleOpen] = useState(false);
  const [peopleId, setPeopleId] = useState(null);   // карточка человека из 👥 на записи памяти
  const [reviewId, setReviewId] = useState(null);   // «Разобрать по одному» из раздела «Я»
  const peoplePending = useApi("/api/people?status=pending");
  const peopleAll = useApi("/api/people");
  const peopleDisp = useApi("/api/people/alias-disputes");
  const [catsOpen, setCatsOpen] = useState(false);
  const catsAll = useApi("/api/cats");
  const [importOpen, setImportOpen] = useState(false);   // проверка импортированных фактов пачками
  const imported = useApi("/api/memory/import/groups");
  const [repeatsOpen, setRepeatsOpen] = useState(false); // повторы по всей Памяти
  const [assistantsOpen, setAssistantsOpen] = useState(false); // «Что меняли помощники»
  useBackLayer(assistantsOpen, () => setAssistantsOpen(false));
  useBackLayer(importOpen, () => setImportOpen(false));
  useBackLayer(repeatsOpen, () => setRepeatsOpen(false));
  useBackLayer(catsOpen, () => setCatsOpen(false));
  useBackLayer(peopleOpen, () => setPeopleOpen(false));
  const repeats = useApi("/api/memory/repeats/count");
  const topics = useApi("/api/memory/topics");   // темы и разделы для выбора раздела факта
  // Разделы Памяти по субъекту: Я · Люди · Коты · Разное (счётчики из /api/memory/sections)
  const secs = useApi("/api/memory/sections");
  const [section, setSection] = useState(() => {
    try { return localStorage.getItem("mem_section") || "me"; } catch (_) { return "me"; }
  });
  const pickSection = (k) => {
    setSection(k);
    try { localStorage.setItem("mem_section", k); } catch (_) { /* приватный режим */ }
  };
  const params = [];
  if (cat !== "all") params.push(`cat=${encodeURIComponent(cat)}`);
  if (q) params.push(`q=${encodeURIComponent(q)}`);
  if (showInactive) params.push("include_inactive=1");
  const path = "/api/memory" + (params.length ? "?" + params.join("&") : "");
  const { data, loading, error, refetch } = useApi(path, [cat, q, showInactive]);
  const view = loading || error ? { items: [], categories: [] } : adaptMemory(data);
  const cats = ["all", ...view.categories];

  const removeMemory = async (m) => {
    if (!confirm(`Удалить из памяти навсегда?\n\n«${m.text}»`)) return;
    setDeletingId(m.id);
    try {
      await apiDelete(`/api/memory/${m.id}`);
      refetch();
    } catch (e) {
      notify("Не получилось удалить: " + e.message);
    } finally {
      setDeletingId(null);
    }
  };

  // the value is shown at once; «сохраняется», «сохранено» or «не сохранилось · повторить» stands under the fact
  const sectionName = (code) => (topics.data?.topics || [])
    .flatMap((t) => t.sections.map((x) => ({ code: x.code, label: `${t.name} · ${x.name}` })))
    .find((x) => x.code === code);
  const fileFact = (m, code) => write(`mem:${m.id}`, { section: sectionName(code) || { code } },
    () => apiPatch(`/api/memory/${m.id}/section`, { code }), refetch);

  // #6: обратимая «неактуально» — toggle is_current, запись остаётся в БД
  const toggleActual = (m) => write(`mem:${m.id}`, { isCurrent: m.isCurrent === false },
    () => apiPatch(`/api/memory/${m.id}`, { is_current: m.isCurrent === false }), refetch);

  // quiet: a reload would search again, at the price of a model call, and the mark would be gone
  const miss = async (trace) => {
    setMissed(q);
    try {
      await apiPost("/api/memory/miss", { trace }, { quiet: true });
    } catch (e) {
      setMissed(null);
      notify("Не получилось: " + e.message);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="page-title">Память</div>
      <Glass
        s={s}
        accent={s.acc}
        onClick={openAdhd}
        style={{ padding: "10px 14px", gridColumn: "1 / -1" }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <div>
            <div style={{ fontSize: fs(11), color: s.acc, fontWeight: 500 }}>СДВГ-профиль</div>
            <div style={{ fontSize: fs(12), color: s.text, marginTop: 2 }}>
              Персональные паттерны и стратегии
            </div>
          </div>
          <ChevronRight size={fs(16)} color={s.tS} />
        </div>
      </Glass>
      {!q && (
        <Glass s={s} accent={s.acc} onClick={() => setAssistantsOpen(true)} style={{ padding: "10px 14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 600 }}>Что меняли помощники</div>
            <ChevronRight size={fs(16)} color={s.tS} />
          </div>
        </Glass>
      )}
      <SearchInput s={s} value={q} onChange={setQ} placeholder="Поиск по памяти" />
      {!q && (
        <div style={{ display: "flex", gap: 6, overflowX: "auto", flexWrap: "nowrap", margin: "0 -16px", padding: "0 16px", scrollbarWidth: "none", WebkitOverflowScrolling: "touch" }}>
          {[["me", "Я", secs.data?.me?.total, secs.data?.me?.pending],
            ["people", "Люди", secs.data?.people?.total, secs.data?.people?.pending],
            ["cats", "Коты", secs.data?.cats?.total, 0],
            ["misc", "Разное", secs.data?.misc?.total, 0]].map(([k, label, n, pend]) => (
            <div key={k} style={{ flexShrink: 0 }}>
              <Pill s={s} active={section === k} onClick={() => pickSection(k)}>
                <Icon name={SECTION_ICON[k]} />
                {label}{n != null ? ` · ${n}` : ""}{pend > 0 ? ` ●${pend}` : ""}
              </Pill>
            </div>
          ))}
        </div>
      )}
      {!q && (imported.data?.pending > 0 || imported.data?.cards > 0) && (
        <Glass s={s} accent={s.acc} onClick={() => setImportOpen(true)} style={{ padding: "10px 14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 600 }}>Импорт на проверке: {imported.data.pending}{imported.data.cards > 0 ? ` · групп: ${imported.data.cards}` : ""}</div>
            <ChevronRight size={fs(16)} color={s.tS} />
          </div>
        </Glass>
      )}
      {!q && repeats.data?.clusters > 0 && (
        <Glass s={s} accent={s.acc} onClick={() => setRepeatsOpen(true)} style={{ padding: "10px 14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 600 }}>Повторы: {repeats.data.clusters}</div>
            <ChevronRight size={fs(16)} color={s.tS} />
          </div>
        </Glass>
      )}
      {!q && secs.error && <ErrorBox s={s} error={secs.error} refetch={secs.refetch} />}
      {!q && section === "me" && !secs.error && (
        secs.data?.me?.id
          ? <PersonCard key={secs.data.me.id} embedded s={s} Sheet={Sheet} id={secs.data.me.id}
              onChanged={() => { secs.refetch(); peoplePending.refetch(); }}
              onStartReview={(id) => { setReviewId(id); setPeopleOpen(true); }} />
          : <Empty s={s} chill text={secs.loading ? "Загружаю..." : "Карточки «Я» ещё нет."} />
      )}
      {!q && section === "people" && (
      <Glass s={s} accent={s.acc} onClick={() => setPeopleOpen(true)} style={{ padding: "10px 14px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>
              Люди{peopleAll.data ? ` · ${peopleAll.data.total}` : ""}
            </div>
            {peoplePending.data?.total > 0 && (
              <div style={{ fontSize: fs(12), color: s.text, marginTop: 2, fontWeight: 600 }}>
                ● На проверке: {peoplePending.data.total}
              </div>
            )}
            {peopleDisp.data?.total > 0 && (
              <div style={{ fontSize: fs(12), color: s.text, marginTop: 2, fontWeight: 600 }}>
                ⚠ Спорные имена: {peopleDisp.data.total}
              </div>
            )}
          </div>
          <ChevronRight size={fs(16)} color={s.tS} />
        </div>
      </Glass>
      )}
      {!q && section === "cats" && (
      <Glass s={s} accent={s.acc} onClick={() => setCatsOpen(true)} style={{ padding: "10px 14px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>
              Коты{catsAll.data ? ` · ${catsAll.data.total}` : ""}
            </div>
            {catsAll.data?.general_count > 0 && (
              <div style={{ fontSize: fs(12), color: s.text, marginTop: 2, fontWeight: 600 }}>
                ● Общее без привязки: {catsAll.data.general_count}
              </div>
            )}
          </div>
          <ChevronRight size={fs(16)} color={s.tS} />
        </div>
      </Glass>
      )}
      {assistantsOpen && createPortal(
        <div className="sky-window day" style={{ fontFamily: B }}>
          <Assistants s={s} onClose={() => { setAssistantsOpen(false); refetch(); secs.refetch(); }} />
        </div>, document.body)}
      {importOpen && createPortal(
        <div className="sky-window day" style={{ fontFamily: B }}>
          <ImportReview s={s} onClose={() => { setImportOpen(false); imported.refetch(); secs.refetch(); peoplePending.refetch(); refetch(); }} />
        </div>, document.body)}
      {repeatsOpen && createPortal(
        <div className="sky-window day" style={{ fontFamily: B }}>
          <RepeatCards s={s} onClose={() => { setRepeatsOpen(false); repeats.refetch(); secs.refetch(); refetch(); }} />
        </div>, document.body)}
      {catsOpen && createPortal(
        <div className="sky-window day" style={{ fontFamily: B }}>
          <CatsTab s={s} Sheet={Sheet} onClose={() => setCatsOpen(false)} onChanged={() => { catsAll.refetch(); refetch(); }} />
        </div>, document.body)}
      {peopleOpen && createPortal(
        <div className="sky-window day" style={{ fontFamily: B }}>
          <PeopleTab s={s} Sheet={Sheet} initialId={peopleId} initialReviewId={reviewId} key={reviewId || "people"}
            onClose={() => { setPeopleOpen(false); setPeopleId(null); setReviewId(null); secs.refetch(); }}
            onChanged={() => { peoplePending.refetch(); peopleAll.refetch(); peopleDisp.refetch(); secs.refetch(); }}
            onOpenClient={(cid) => { setPeopleOpen(false); setPeopleId(null); openClientFromPeople?.(cid); }} />
        </div>, document.body)}
      {(q || section === "misc") && (<>
      {/* #6: показать записи, помеченные «неактуально» (is_current=false) */}
      <div style={{ alignSelf: "flex-start" }}>
        <Pill s={s} active={showInactive} onClick={() => setShowInactive((v) => !v)}>
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <EyeOff size={fs(13)} />
            {showInactive ? "Скрыть неактуальные" : "Неактуальные"}
          </span>
        </Pill>
      </div>
      {/* #62: 10+ канонических чипов категорий рвались на 4 строки — горизонтальный
          скролл в одну строку без wrap, как тут с табами повсюду в боте. */}
      <div style={{
        display: "flex", gap: 6, overflowX: "auto", flexWrap: "nowrap",
        margin: "0 -16px", padding: "0 16px",
        scrollbarWidth: "none", WebkitOverflowScrolling: "touch",
      }}>
        {cats.map((c) => (
          <div key={c} style={{ flexShrink: 0 }}>
            <Pill s={s} active={cat === c} onClick={() => setCat(c)}>
              {c === "all" ? "Все" : c}
            </Pill>
          </div>
        ))}
      </div>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}

      {/* «💰 Лимит» — сгруппированный вид: секции Постоянные/Разовые/Лимиты/Доход */}
      {!loading && !error && view.groups && (
        (view.groups.length === 0)
          ? <Empty s={s} chill text="Бюджет ещё не настроен — открой /budget в боте." />
          : view.groups.map((g) => (
            <div key={g.title} style={{ marginBottom: 6 }}>
              <SectionLabel s={s} meta={g.meta}>
                {g.subtitle ? `${g.title} · ${g.subtitle}` : g.title}
              </SectionLabel>
              {g.items.map((it) => (
                <Glass key={it.id} s={s} style={{ padding: "10px 14px", marginBottom: 4 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <span style={{ flex: 1, minWidth: 0, fontSize: fs(14), color: s.text, wordBreak: "break-word" }}>
                      {it.emoji ? `${it.emoji} ` : ""}{it.name}
                    </span>
                    <span style={{ flexShrink: 0, fontSize: fs(14), color: s.text, fontWeight: 500 }}>
                      {it.amount.toLocaleString("ru")} {it.unit}
                    </span>
                  </div>
                </Glass>
              ))}
            </div>
          ))
      )}

      {!loading && !error && !view.groups && view.items.length === 0 && (
        cat === "all"
          ? <Empty s={s} title="Память пуста" text="Тут будут твои заметки и паттерны." />
          : <Empty s={s} chill text="Нет записей в этой категории." />
      )}
      {!loading && !error && !view.groups && view.items.map((item) => {
        const row = pending.get(`mem:${item.id}`);
        const m = row ? { ...item, ...row.fields } : item;
        // #49(a): иконка категории справа (как в задачах/списках), без текстовой
        // подписи внизу карточки.
        const catEmojiOnly = plain(m.cat);
        const busy = deletingId === m.id || row?.state === "saving";
        const dim = m.isCurrent === false;
        const sub = [m.section?.label, m.key && !m.personId && `ключ: ${m.key}`, m.related && !m.personId && `про: ${m.related}`]
          .filter(Boolean).join("  ·  ");
        const expanded = expandedId === m.id;
        return (
          <Glass key={m.id} s={s} style={{ padding: "10px 14px", marginBottom: 4, opacity: dim ? 0.5 : 1 }}>
            <div style={{ display: "flex", alignItems: "flex-start", gap: 10 }}>
              <span
                onClick={() => setExpandedId(expanded ? null : m.id)}
                style={{ flex: 1, minWidth: 0, fontSize: fs(13), color: s.text, wordBreak: "break-word", cursor: "pointer" }}
              >
                {m.personName && <b>{m.personName}: </b>}{m.text}
                {dim && <span style={{ color: s.tS, fontSize: fs(11) }}>  (неактуально)</span>}
                {/* #6 (1a): ключ / связь — мелкой строкой под текстом */}
                {sub && (
                  <span style={{ display: "block", marginTop: 3, fontSize: fs(11), color: s.tS }}>
                    {sub}
                  </span>
                )}
                {/* #6 (2): дата — в детализации по тапу */}
                {expanded && m.date && (
                  <span style={{ display: "block", marginTop: 3, fontSize: fs(11), color: s.tS }}>
                    <Icon name="cal" /> {m.date}
                  </span>
                )}
                {/* провенанс (факты о людях): цитата-основание, платформа, дата сообщения */}
                {expanded && (m.quote || m.platform || m.messageDate) && (
                  <span style={{ display: "block", marginTop: 4, fontSize: fs(11), color: s.tS, lineHeight: 1.4 }}>
                    {m.quote && <span style={{ display: "block", fontStyle: "italic" }}>«{m.quote}»</span>}
                    {provenanceLine({ platform: m.platform, message_date: m.messageDate }) && (
                      <span style={{ display: "block", fontWeight: 600 }}>
                        {provenanceLine({ platform: m.platform, message_date: m.messageDate })}
                      </span>
                    )}
                  </span>
                )}
              </span>
              {catEmojiOnly && !m.personId && (
                <span title={m.cat} style={{
                  display: "inline-flex", alignItems: "center",
                  padding: "3px 9px", borderRadius: 10,
                  fontSize: fs(13), background: `${s.acc}33`, color: s.text, fontWeight: 500,
                  flexShrink: 0, whiteSpace: "nowrap",
                }}>
                  {catEmojiOnly}
                </span>
              )}
              {m.personId && (
                <span
                  role="button" aria-label="Открыть карточку человека" title="Открыть карточку человека"
                  onClick={() => { setPeopleId(m.personId); setPeopleOpen(true); }}
                  style={{ flexShrink: 0, cursor: "pointer", fontSize: fs(15), lineHeight: 1 }}
                ><Icon name="ppl" /></span>
              )}
              {/* #6 (3): обратимая «неактуально» */}
              {m.isCurrent === false ? (
                <RotateCcw
                  size={fs(15)}
                  color={s.acc}
                  style={{ flexShrink: 0, cursor: busy ? "default" : "pointer", opacity: busy ? 0.4 : 0.7 }}
                  onClick={() => !busy && toggleActual(m)}
                />
              ) : (
                <EyeOff
                  size={fs(15)}
                  color={s.tS}
                  style={{ flexShrink: 0, cursor: busy ? "default" : "pointer", opacity: busy ? 0.4 : 0.6 }}
                  onClick={() => !busy && toggleActual(m)}
                />
              )}
              <Trash2
                size={fs(15)}
                color={s.red}
                style={{ flexShrink: 0, cursor: busy ? "default" : "pointer", opacity: busy ? 0.4 : 0.6 }}
                onClick={() => !busy && removeMemory(m)}
              />
            </div>
            <SaveMark row={row} />
            {expanded && (topics.data?.topics || []).length > 0 && (
              <select
                aria-label="Раздел факта"
                value={m.section?.code || ""}
                disabled={busy}
                onChange={(e) => fileFact(m, e.target.value)}
                style={{ marginTop: 6, width: "100%", padding: "6px 8px", borderRadius: 10, fontSize: fs(12),
                  background: "rgba(var(--g), .55)", color: s.text, border: `1px solid ${s.tS}55` }}
              >
                <option value="" disabled>Раздел не выбран</option>
                {topics.data.topics.filter((t) => t.subject === (m.subject || "self")).map((t) => (
                  <optgroup key={t.code} label={t.name}>
                    {t.sections.map((x) => <option key={x.code} value={x.code}>{t.name} · {x.name}</option>)}
                  </optgroup>
                ))}
              </select>
            )}
          </Glass>
        );
      })}
      {q && !loading && !error && data?.trace && (
        <div style={{ alignSelf: "flex-start" }}>
          <Pill s={s} active={missed === q} onClick={() => missed !== q && miss(data.trace)}>
            {missed === q ? "Записал: не то" : "не то"}
          </Pill>
        </div>
      )}
      </>)}
    </div>
  );
}
