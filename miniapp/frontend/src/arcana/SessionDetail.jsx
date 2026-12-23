// Arcana: the session screen (cards, triplets, verdict).
import { useEffect, useRef, useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptSessionGroup } from "../adapters";
import { apiPost, apiStream } from "../api";
import { Camera } from "lucide-react";
import { T, fs } from "../theme.js";
import { sanitizeHtml } from "../helpers.js";
import { Empty, ErrorBox, Glass, SectionLabel } from "../ui/primitives.jsx";
import { AreaChips, SESS_STATUS_GLYPH, StatusTag } from "./Sessions.jsx";

// ═══════════════════════════════════════════════════════════════
// SESSION DETAIL SHEET
// ═══════════════════════════════════════════════════════════════

function SessionPhoto({ s, id, url, onUploaded, uploadPath }) {
  const fileRef = useRef(null);
  const [busy, setBusy] = useState(false);
  const [localUrl, setLocalUrl] = useState(url || null);
  const path = uploadPath || `/api/arcana/sessions/${id}/photo`;

  const onPick = () => {
    if (fileRef.current && !busy) fileRef.current.click();
  };
  const onFile = async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) {
      alert("Файл > 5 МБ");
      return;
    }
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", f);
      const r = await fetch(path, {
        method: "POST",
        headers: { "X-Telegram-Init-Data": (window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "") },
        body: fd,
      });
      if (!r.ok) {
        const err = await r.json().catch(() => ({ detail: "error" }));
        alert("Не получилось: " + (err.detail || r.status));
        return;
      }
      const d = await r.json();
      setLocalUrl(d.url);
      onUploaded && onUploaded();
    } catch (err) {
      alert("Ошибка: " + err.message);
    } finally {
      setBusy(false);
    }
  };

  if (localUrl) {
    return (
      <Glass s={s} style={{ padding: 4, marginBottom: 12 }}>
        <img src={localUrl} alt="Фото расклада" style={{
          width: "100%", borderRadius: 8, display: "block",
        }} />
      </Glass>
    );
  }

  return (
    <>
      <Glass
        s={s}
        onClick={onPick}
        style={{
          padding: "22px 14px", marginBottom: 12, textAlign: "center",
          border: `1.5px dashed ${s.brd}`, cursor: busy ? "wait" : "pointer",
        }}
      >
        <Camera size={fs(26)} color={s.tM} style={{ margin: "0 auto 6px", display: "block" }} />
        <div style={{ fontSize: fs(11), color: s.tS }}>
          {busy ? "Загружаю..." : "Нажми чтобы загрузить фото расклада"}
        </div>
      </Glass>
      <input ref={fileRef} type="file" accept="image/*" style={{ display: "none" }} onChange={onFile} />
    </>
  );
}

function SessionSummary({ s, id, interp }) {
  const [summary, setSummary] = useState(null);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(true);

  const load = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const r = await apiPost(`/api/arcana/sessions/${id}/summarize`);
      setSummary(r.summary || "");
    } catch (e) {
      alert("Не получилось: " + e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!interp) return null;

  return (
    <Glass s={s} style={{ padding: "10px 14px", marginBottom: 8 }}>
      <div
        onClick={() => setExpanded(!expanded)}
        style={{ display: "flex", justifyContent: "space-between", cursor: "pointer", fontSize: fs(12), color: s.acc, fontWeight: 500 }}
      >
        <span>⚡ Короткая суть</span>
        <span>{expanded ? "▾" : "▸"}</span>
      </div>
      {expanded && (
        <div style={{ marginTop: 6, fontSize: fs(13), color: s.text, lineHeight: 1.5 }}>
          {summary ? (
            summary
          ) : (
            <div
              onClick={load}
              style={{
                display: "inline-block", padding: "4px 10px", borderRadius: 6,
                background: `${s.acc}22`, color: s.acc, cursor: busy ? "wait" : "pointer",
                fontSize: fs(12),
              }}
            >
              {busy ? "Генерирую..." : "Сгенерировать саммари"}
            </div>
          )}
        </div>
      )}
    </Glass>
  );
}

function TarotCardTile({ s, card, deckId }) {
  const [imgOk, setImgOk] = useState(true);
  const hasFile = card.file && imgOk;
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 6 }}>
      {hasFile ? (
        <img
          src={`/decks/${deckId}/${card.file}`}
          alt={card.en}
          onError={() => setImgOk(false)}
          style={{
            width: "100%", height: "auto", display: "block",
            borderRadius: 6, boxShadow: `0 2px 8px ${s.brd}`,
          }}
        />
      ) : (
        <div style={{
          width: "100%", aspectRatio: "2/3", borderRadius: 6,
          background: s.card, border: `1px solid ${s.brd}`,
          display: "flex", alignItems: "center", justifyContent: "center",
          fontSize: fs(32),
        }}>🃏</div>
      )}
      <div style={{ textAlign: "center", width: "100%" }}>
        <div style={{ fontSize: fs(11), color: s.text, fontWeight: 500, lineHeight: 1.2 }}>
          {card.en || card.raw || "—"}
        </div>
      </div>
    </div>
  );
}

// wave8: вердикт триплета → стиль кнопок
const VERDICT_BTN = [
  { v: "yes",  ic: "✅", lbl: "Сбылось",   c: "#22c55e", status: "✅ Да" },
  { v: "half", ic: "〰️", lbl: "Частично", c: "#f59e0b", status: "〰️ Частично" },
  { v: "no",   ic: "❌", lbl: "Нет",       c: "#ef4444", status: "❌ Нет" },
];

function VerdictRow({ s, current, busy, onPick }) {
  return (
    <div style={{ display: "flex", gap: 6 }}>
      {VERDICT_BTN.map((b) => {
        const active = current === b.v;
        return (
          <div key={b.v} onClick={() => !busy && onPick(b)} style={{
            flex: 1, textAlign: "center", padding: "10px 4px", borderRadius: 10,
            background: active ? `${b.c}28` : s.card,
            border: `1px solid ${active ? b.c : b.c + "44"}`,
            color: b.c, fontSize: fs(12), fontWeight: 500,
            cursor: busy ? "progress" : "pointer", opacity: busy ? 0.6 : 1,
            backdropFilter: "blur(10px)",
          }}>{b.ic} {b.lbl}</div>
        );
      })}
    </div>
  );
}

function TripletSlide({ s, t, deckId, onVerdict }) {
  const [accordion, setAccordion] = useState(false);
  const [busy, setBusy] = useState(false);
  const [current, setCurrent] = useState(t.verdict || "wait");
  const cards = (t.cards || []).slice(0, 3);
  const hasBottom = !!t.bottomCard;

  const submit = async (b) => {
    setBusy(true);
    try {
      await apiPost(`/api/arcana/sessions/${t.id}/verify`, { status: b.status });
      setCurrent(b.v);
      onVerdict && onVerdict(t.id, b.v);
    } catch (e) {
      alert("Не получилось: " + e.message);
    } finally { setBusy(false); }
  };

  return (
    <div>
      <Glass s={s} style={{ padding: "12px 14px", marginBottom: 12 }}>
        <div style={{ ...T.h2 }}>
          {t.q || "—"}
        </div>
        <div style={{ fontSize: fs(11), opacity: 0.65, marginTop: 4, display: "flex", gap: 6, flexWrap: "wrap" }}>
          {[t.client, t.deck, t.date].filter(Boolean).map((it, i) => <span key={i}>{it}</span>)}
        </div>
        {/* #10: связь с плановой Работой (sessions.work_id → works) */}
        {t.fromWork && (
          <div style={{ fontSize: fs(11), color: s.tS, marginTop: 4 }}>
            🔮 из работы «{t.fromWork.title}»
          </div>
        )}
        {/* #84: расклад-просмотр до/после ритуала (sessions.ritual_id → rituals) */}
        {t.fromRitual && (
          <div style={{ fontSize: fs(11), color: s.tS, marginTop: 4 }}>
            🕯️ просмотр ритуала «{t.fromRitual.title}»
          </div>
        )}
      </Glass>

      <SectionLabel s={s}>Карты</SectionLabel>
      <div className={hasBottom ? "cards-grid-4" : "cards-grid-4 no-bottom"}>
        {cards.map((c, i) => (
          <div key={i} className="card-wrap">
            <TarotCardTile s={s} card={c} deckId={deckId} />
          </div>
        ))}
        {hasBottom && (
          <div className="card-wrap card-bottom-wrap">
            <TarotCardTile s={s} card={t.bottomCard} deckId={deckId} />
          </div>
        )}
      </div>

      {t.summary && (
        <Glass s={s} style={{ padding: "10px 14px", marginBottom: 10 }}>
          <div style={{ fontSize: fs(10), color: s.acc, marginBottom: 4 }}>⚡ Саммари</div>
          <div style={{ fontSize: fs(13), color: s.text, lineHeight: 1.5 }}>{t.summary}</div>
        </Glass>
      )}

      {t.interp && (
        <>
          <div onClick={() => setAccordion(!accordion)} style={{
            cursor: "pointer", padding: "10px 14px", borderRadius: 10,
            background: s.card, border: `1px solid ${s.brd}`, marginBottom: 10,
            display: "flex", justifyContent: "space-between", alignItems: "center",
            fontSize: fs(12), color: s.acc, fontWeight: 500,
          }}>
            <span>📝 Полная трактовка</span>
            <span>{accordion ? "▾" : "▸"}</span>
          </div>
          {accordion && (
            <Glass s={s} accent={s.acc} style={{ padding: "12px 14px", marginBottom: 10 }}>
              <div className="trip-interp"
                   style={{ fontSize: fs(13), color: s.text }}
                   dangerouslySetInnerHTML={{ __html: sanitizeHtml(t.interp) }} />
            </Glass>
          )}
        </>
      )}

      <SectionLabel s={s}>Сбылось?</SectionLabel>
      <VerdictRow s={s} current={current} busy={busy} onPick={submit} />
    </div>
  );
}

function SessionPagerOverview({ s, group, onJump, onSummarize, summarizing }) {
  return (
    <div>
      <Glass s={s} style={{ padding: "14px 16px", marginBottom: 12 }}>
        <div style={{ fontSize: fs(11), color: s.acc, marginBottom: 4 }}>
          🃏 {group.category || "Сессия"}
        </div>
        <div style={{ ...T.h1 }}>
          {group.title}
        </div>
        <div style={{ fontSize: fs(11), opacity: 0.65, marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
          {[group.client, group.firstDate, `${group.triplets.length} триплетов`]
            .filter(Boolean).map((it, i) => <span key={i}>{it}</span>)}
        </div>
        {/* #10: связь с плановой Работой (sessions.work_id → works) */}
        {group.triplets[0]?.fromWork && (
          <div style={{ fontSize: fs(11), color: s.tS, marginTop: 4 }}>
            🔮 из работы «{group.triplets[0].fromWork.title}»
          </div>
        )}
        {/* #84: сессия-просмотр до/после ритуала (sessions.ritual_id → rituals) */}
        {group.triplets[0]?.fromRitual && (
          <div style={{ fontSize: fs(11), color: s.tS, marginTop: 4 }}>
            🕯️ просмотр ритуала «{group.triplets[0].fromRitual.title}»
          </div>
        )}
        {/* #204: финансы расклада (Источник · Сумма · долг / бартер) */}
        {(() => {
          const t0 = group.triplets[0] || {};
          if (!(t0.price > 0 || t0.barterWhat)) return null;
          const debt = t0.debt ?? Math.max(0, (t0.price || 0) - (t0.paid || 0));
          return (
            <div style={{ fontSize: fs(12), marginTop: 6, fontWeight: 500, color: debt > 0 ? s.red : s.acc }}>
              {t0.barterWhat
                ? `🔄 бартер: ${t0.barterWhat}`
                : `💳 ${t0.source ? t0.source + " · " : ""}${(t0.price || 0).toLocaleString()} ₽${debt > 0 ? ` · долг ${debt.toLocaleString()} ₽` : " · оплачено"}`}
            </div>
          );
        })()}
      </Glass>

      <SessionPhoto
        s={s}
        url={group.photoUrl}
        uploadPath={`/api/arcana/sessions/by-slug/${group.slug}/photo`}
      />

      <Glass s={s} style={{ padding: "10px 14px", marginBottom: 10 }}>
        <div style={{ fontSize: fs(10), color: s.acc, marginBottom: 6 }}>⚡ Общее саммари</div>
        {group.summary || summarizing ? (
          <div style={{ fontSize: fs(13), color: s.text, lineHeight: 1.5 }}>
            {group.summary}
            {summarizing && <span style={{ opacity: 0.5 }}>▍</span>}
          </div>
        ) : (
          <div onClick={onSummarize} style={{
            display: "inline-block", padding: "4px 10px", borderRadius: 6,
            background: `${s.acc}22`, color: s.acc,
            cursor: summarizing ? "wait" : "pointer", fontSize: fs(12),
          }}>{summarizing ? "Генерирую..." : "Сгенерировать саммари"}</div>
        )}
      </Glass>

      <SectionLabel s={s}>Вопросы сессии</SectionLabel>
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {group.triplets.map((t, idx) => {
          const v = t.verdict || "wait";
          const ic = SESS_STATUS_GLYPH[v] || (v === "yes" ? "✅" : v === "half" ? "〰️" : v === "no" ? "❌" : "⏳");
          return (
            <div key={t.id || idx} className="glass tap"
                 style={{ padding: "10px 14px" }}
                 onClick={() => onJump(idx + 1)}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>
                    {idx + 1}) {t.q || "—"}
                  </div>
                  {t.summary && (
                    <div style={{ fontSize: fs(11), color: s.tM, marginTop: 2, lineHeight: 1.4 }}>
                      {t.summary.length > 90 ? t.summary.slice(0, 90) + "…" : t.summary}
                    </div>
                  )}
                </div>
                <span style={{ fontSize: fs(16) }}>{ic}</span>
              </div>
            </div>
          );
        })}
      </div>

      <div style={{
        display: "flex", gap: 12, marginTop: 14, padding: "10px 14px",
        borderRadius: 10, background: s.card, border: `1px solid ${s.brd}`,
        fontSize: fs(11), color: s.tM, justifyContent: "space-between",
      }}>
        <span>Всего: <b style={{ color: s.text }}>{group.triplets.length}</b></span>
        {Object.entries({ yes: "✅", half: "〰️", no: "❌", wait: "⏳" }).map(([k, ic]) => {
          const n = group.triplets.filter((t) => (t.verdict || "wait") === k).length;
          return n > 0 ? <span key={k}>{ic} {n}</span> : null;
        })}
      </div>
    </div>
  );
}

// Тема (#189): агрегат subject_id — саммари темы сверху + список сессий-
// событий за всё время (session_name как он был на тот момент). По тапу на
// событие открывается обычный SessionDetail (пейджер триплетов), см. вызов
// onOpenEvent в SessionDetail. Визуально — тот же язык, что и
// SessionPagerOverview (Glass-карточки + SectionLabel + glass-tap список).
function ThemeOverview({ s, group, onOpenEvent, onSummarize, summarizing }) {
  const events = group.events || [];
  return (
    <div>
      <Glass s={s} style={{ padding: "14px 16px", marginBottom: 12 }}>
        <div style={{ fontSize: fs(11), color: s.acc, marginBottom: 4 }}>
          🧠 Тема
        </div>
        <div style={{ ...T.h1 }}>
          {group.title}
        </div>
        <div style={{ fontSize: fs(11), opacity: 0.65, marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
          {[group.client, `${events.length} сессий`, `${(group.triplets || []).length} триплетов всего`]
            .filter(Boolean).map((it, i) => <span key={i}>{it}</span>)}
        </div>
        <AreaChips s={s} areas={group.areas} />
      </Glass>

      <Glass s={s} style={{ padding: "10px 14px", marginBottom: 10 }}>
        <div style={{ fontSize: fs(10), color: s.acc, marginBottom: 6 }}>⚡ Саммари темы</div>
        {group.summary || summarizing ? (
          <div style={{ fontSize: fs(13), color: s.text, lineHeight: 1.5 }}>
            {group.summary}
            {summarizing && <span style={{ opacity: 0.5 }}>▍</span>}
          </div>
        ) : (
          <div onClick={onSummarize} style={{
            display: "inline-block", padding: "4px 10px", borderRadius: 6,
            background: `${s.acc}22`, color: s.acc,
            cursor: summarizing ? "wait" : "pointer", fontSize: fs(12),
          }}>{summarizing ? "Генерирую..." : "Сгенерировать саммари"}</div>
        )}
      </Glass>

      <SectionLabel s={s}>Сессии темы</SectionLabel>
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {events.map((ev, idx) => (
          <div key={ev.slug || idx} className="glass tap"
               style={{ padding: "10px 14px" }}
               onClick={() => onOpenEvent(ev.slug)}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>
                  {ev.sessionName || "—"}
                </div>
                <div style={{ fontSize: fs(11), color: s.tM, marginTop: 2 }}>
                  {[ev.date, `${ev.tripletCount} трип.`].filter(Boolean).join(" · ")}
                </div>
              </div>
              <StatusTag s={s} status={ev.status} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function SessionDetail({ s, id, slug }) {
  const rootSlug = slug || id;
  // Тема (#189) открывается прямо по своему slug ("subj-N"). Тап по сессии-
  // событию внутри темы переключает activeSlug на неё же, не открывая новый
  // Sheet — backSlug держит slug темы, чтобы вернуться назад.
  const [activeSlug, setActiveSlug] = useState(rootSlug);
  const [backSlug, setBackSlug] = useState(null);
  useEffect(() => {
    setActiveSlug(rootSlug);
    setBackSlug(null);
  }, [rootSlug]);

  const { data, loading, error, refetch } = useApi(
    activeSlug ? `/api/arcana/sessions/by-slug/${activeSlug}` : null, [activeSlug]
  );
  const [page, setPage] = useState(0);
  const [summarizing, setSummarizing] = useState(false);
  const [localSummary, setLocalSummary] = useState(null);
  useEffect(() => {
    setPage(0);
    setSummarizing(false);
    setLocalSummary(null);
  }, [activeSlug]);

  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const group = adaptSessionGroup(data);
  if (!group) return null;

  const isSolo = group.isSolo || (group.triplets || []).length <= 1;

  // #191: SSE-стриминг вместо одного блокирующего POST — текст допечатывается
  // по мере генерации Sonnet. localSummary стартует с "" (не null), чтобы
  // groupForRender.summary сразу стал непустой строкой-в-процессе — иначе
  // "" || group.summary откатился бы на null/старое значение между чанками.
  const summarize = async () => {
    if (summarizing || (isSolo && !group.subjectId)) return;
    setSummarizing(true);
    setLocalSummary("");
    try {
      const done = await apiStream(
        `/api/arcana/sessions/by-slug/${group.slug}/summarize/stream`,
        (delta) => setLocalSummary((prev) => (prev ?? "") + delta),
      );
      if (done && typeof done.summary === "string") setLocalSummary(done.summary);
    } catch (e) {
      alert("Не получилось: " + e.message);
      setLocalSummary(null);
    } finally { setSummarizing(false); }
  };

  const groupForRender = {
    ...group,
    summary: localSummary !== null ? localSummary : group.summary,
  };

  // Тема (subject_id) на верхнем уровне — не сессия-событие, а список
  // сессий-событий за всё время + агрегированное саммари темы.
  if (group.subjectId && !backSlug) {
    return (
      <ThemeOverview
        s={s} group={groupForRender}
        onSummarize={summarize} summarizing={summarizing}
        onOpenEvent={(evSlug) => { setBackSlug(activeSlug); setActiveSlug(evSlug); }}
      />
    );
  }

  const triplets = group.triplets || [];
  const totalSlides = isSolo ? triplets.length : triplets.length + 1;
  const showOverview = !isSolo && page === 0;
  const tripletIdx = isSolo ? page : page - 1;
  const t = triplets[tripletIdx];
  const deckId = t?.deckId || "rider-waite";

  const handleVerdict = (tid, newV) => {
    triplets.forEach((tt) => { if (tt.id === tid) tt.verdict = newV; });
  };

  return (
    <div>
      {backSlug && (
        <div className="tap" onClick={() => { setActiveSlug(backSlug); setBackSlug(null); }} style={{
          fontSize: fs(12), color: s.acc, marginBottom: 10, cursor: "pointer",
        }}>‹ Назад к теме</div>
      )}
      {!isSolo && (
        <div style={{
          display: "flex", justifyContent: "center", gap: 6, marginBottom: 10,
        }}>
          {Array.from({ length: totalSlides }).map((_, i) => (
            <div key={i} onClick={() => setPage(i)} style={{
              width: i === page ? 22 : 6, height: 6, borderRadius: 3,
              background: i === page ? s.acc : s.brd, cursor: "pointer",
              transition: "width 0.2s",
            }} />
          ))}
        </div>
      )}

      {showOverview ? (
        <SessionPagerOverview
          s={s} group={groupForRender}
          onJump={(slideIdx) => setPage(slideIdx)}
          onSummarize={summarize} summarizing={summarizing}
        />
      ) : t ? (
        <TripletSlide key={t.id} s={s} t={t} deckId={deckId} onVerdict={handleVerdict} />
      ) : null}

      {!isSolo && (
        <div style={{
          display: "flex", justifyContent: "space-between",
          marginTop: 14, gap: 8,
        }}>
          <div onClick={() => page > 0 && setPage(page - 1)} style={{
            flex: 1, textAlign: "center", padding: "10px",
            borderRadius: 10, background: s.card,
            border: `1px solid ${s.brd}`, opacity: page > 0 ? 1 : 0.3,
            cursor: page > 0 ? "pointer" : "default", fontSize: fs(12),
          }}>‹ {page === 1 ? "Все вопросы" : "Назад"}</div>
          <div onClick={() => page < totalSlides - 1 && setPage(page + 1)} style={{
            flex: 1, textAlign: "center", padding: "10px",
            borderRadius: 10, background: s.card,
            border: `1px solid ${s.brd}`, opacity: page < totalSlides - 1 ? 1 : 0.3,
            cursor: page < totalSlides - 1 ? "pointer" : "default", fontSize: fs(12),
          }}>{page < totalSlides - 1 ? "Дальше ›" : "—"}</div>
        </div>
      )}
    </div>
  );
}

export function VerifyButtons({ s, id, path, action, options, onDone }) {
  const [busy, setBusy] = useState(false);
  const click = async (status) => {
    if (busy) return;
    setBusy(true);
    try {
      await apiPost(`${path}/${id}/${action}`, { status });
      if (onDone) onDone();
    } catch (e) {
      alert(`Не получилось: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <SectionLabel s={s}>{action === "verify" ? "Статус сбылось" : "Результат"}</SectionLabel>
      <div style={{ display: "flex", gap: 6 }}>
        {options.map((b, i) => (
          <div
            key={i}
            onClick={() => click(b.status)}
            style={{
              flex: 1,
              textAlign: "center",
              padding: "10px 4px",
              borderRadius: 10,
              background: s.card,
              border: `1px solid ${b.c}44`,
              color: b.c,
              fontSize: fs(12),
              fontWeight: 500,
              cursor: busy ? "progress" : "pointer",
              opacity: busy ? 0.6 : 1,
              backdropFilter: "blur(10px)",
            }}
          >
            {b.label}
          </div>
        ))}
      </div>
    </>
  );
}
