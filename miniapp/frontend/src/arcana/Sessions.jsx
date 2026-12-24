// Arcana: sessions tab.
import { useEffect, useMemo, useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptSessions } from "../adapters";
import { T, fs } from "../theme.js";
import { Empty, ErrorBox, Pill } from "../ui/primitives.jsx";

// ═══════════════════════════════════════════════════════════════
// ARCANA — SESSIONS
// ═══════════════════════════════════════════════════════════════

// wave8: статус сессии → glyph
export const SESS_STATUS_GLYPH = { wait: "⏳", proc: "🔄", part: "〰️", done: "✅" };

const SESS_STATUS_LABEL = { wait: "ждёт", proc: "в работе", part: "частично", done: "сбылось" };

export function StatusTag({ s, status }) {
  const g = SESS_STATUS_GLYPH[status] || "⏳";
  const lbl = SESS_STATUS_LABEL[status] || "ждёт";
  const c = status === "done" ? "#22c55e" : status === "part" ? "#f59e0b" : status === "proc" ? s.acc : s.tM;
  return (
    <span style={{
      fontSize: fs(11), color: c, padding: "2px 8px", borderRadius: 999,
      background: `${c}1a`, border: `1px solid ${c}33`, whiteSpace: "nowrap",
    }}>{g} {lbl}</span>
  );
}

function BreakdownChips({ s, breakdown }) {
  const items = [
    { k: "yes",  ic: "✅", c: "#22c55e" },
    { k: "half", ic: "〰️", c: "#f59e0b" },
    { k: "no",   ic: "❌", c: "#ef4444" },
    { k: "wait", ic: "⏳", c: s.tM },
  ];
  return (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
      {items.filter((it) => (breakdown?.[it.k] ?? 0) > 0).map((it) => (
        <span key={it.k} style={{
          fontSize: fs(11), color: it.c, padding: "1px 6px", borderRadius: 8,
          background: `${it.c}14`, border: `1px solid ${it.c}33`,
        }}>{it.ic} {breakdown[it.k]}</span>
      ))}
    </div>
  );
}

// Область (тема вопроса — Работа/Отношения/...) — содержательнее для поиска,
// чем category (тип расклада/структура, ADR-0018). Показываем как чипы;
// category — мелким текстом в метастроке карточки (см. #варианта ниже).
export function AreaChips({ s, areas }) {
  if (!areas?.length) return null;
  return (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
      {areas.map((a) => (
        <span key={a} style={{
          fontSize: fs(11), color: s.acc, padding: "1px 6px", borderRadius: 8,
          background: `${s.acc}14`, border: `1px solid ${s.acc}33`,
        }}>{a}</span>
      ))}
    </div>
  );
}

export function ArSessions({ s, openSession, sessFilterRequest, consumeSessFilter, sessChangedSig }) {
  const [f, setF] = useState("all");
  // Внешний триггер из ArDay → выставить wait и сбросить запрос.
  useEffect(() => {
    if (sessFilterRequest && consumeSessFilter) {
      setF(sessFilterRequest);
      consumeSessFilter();
    }
  }, [sessFilterRequest, consumeSessFilter]);
  let path = "/api/arcana/sessions";
  if (f === "wait") path += "?filter=status:wait";
  else if (f === "done") path += "?filter=status:done";
  else if (f.startsWith("area:")) path += `?filter=${encodeURIComponent(f)}`;
  const { data, loading, error, refetch } = useApi(path, [f, sessChangedSig]);
  const list = loading || error ? [] : adaptSessions(data);

  // Кнопки «Область» строим из реально встречающихся значений, а не хардкодом
  // 6 констант — тянем полный (без фильтра по area) список отдельно, иначе
  // при активном area-фильтре набор кнопок схлопнется до одной.
  const { data: allSessData } = useApi("/api/arcana/sessions", [sessChangedSig]);
  const areaOptions = useMemo(() => {
    const set = new Set();
    (allSessData?.sessions || []).forEach((x) => (x.areas || []).forEach((a) => a && set.add(a)));
    return Array.from(set);
  }, [allSessData]);

  const pinned = list.find((x) => x.status === "wait" || x.status === "proc");
  const filters = [
    { k: "all",  l: "Все" },
    { k: "wait", l: "⏳ Непроверенные" },
    { k: "done", l: "Сбылось" },
    ...areaOptions.map((a) => ({ k: `area:${a}`, l: a })),
  ];
  const total = list.length;
  const waitCount = list.filter((x) => x.status === "wait" || x.status === "proc").length;

  const handleOpen = (x) => openSession({ slug: x.slug, isSolo: x.isSolo });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
        <span className="page-title">Сессии</span>
        {waitCount > 0 && (
          <span style={{ fontSize: fs(11), color: s.amber }}>
            ⏳ {waitCount} в работе · {total} всего
          </span>
        )}
      </div>
      <div className="tabrow" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {filters.map((it) => (
          <Pill key={it.k} s={s} active={f === it.k} onClick={() => setF(it.k)}>
            {it.l}
          </Pill>
        ))}
      </div>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && list.length === 0 && (
        <Empty s={s} emoji="🔮" title="Сессий нет" text="Пока тишина — карты ждут." />
      )}
      {!loading && !error && pinned && f === "all" && (
        <div className="glass tap" style={{
          padding: "14px 16px", marginBottom: 6, border: `1px solid ${s.acc}55`,
          background: `linear-gradient(180deg, ${s.acc}10, transparent)`,
        }} onClick={() => handleOpen(pinned)}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "start", gap: 8 }}>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: fs(10), color: s.acc, marginBottom: 4 }}>📌 в работе</div>
              <div style={{ ...T.h2 }}>
                {pinned.title}
              </div>
              <div style={{ fontSize: fs(11), opacity: 0.65, marginTop: 4, display: "flex", gap: 6, flexWrap: "wrap" }}>
                {[
                  pinned.client && `${pinned.clientType ? pinned.clientType + " " : ""}${pinned.client}`,
                  pinned.firstDate,
                  `${pinned.tripletCount} трип.`,
                  pinned.hasBarter && "🔄 бартер",
                ]
                  .filter(Boolean).map((it, i) => <span key={i}>{it}</span>)}
                {pinned.lastDate && pinned.rawLastDate !== pinned.rawDate && (
                  <span style={{ opacity: 0.5, fontSize: fs(10) }}>· обновлено {pinned.lastDate}</span>
                )}
                {pinned.category && (
                  <span style={{ opacity: 0.45, fontSize: fs(10) }}>· {pinned.category}</span>
                )}
              </div>
              <AreaChips s={s} areas={pinned.areas} />
              <BreakdownChips s={s} breakdown={pinned.breakdown} />
            </div>
            <StatusTag s={s} status={pinned.status} />
          </div>
        </div>
      )}
      {!loading && !error && list.filter((x) => f !== "all" || x.slug !== pinned?.slug).map((x) => (
        <div key={x.slug} className="glass tap" style={{ padding: "12px 14px", marginBottom: 6 }} onClick={() => handleOpen(x)}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "start", gap: 8 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ ...T.h2 }}>
                {x.title || "—"}
              </div>
              <div style={{ fontSize: fs(11), opacity: 0.65, marginTop: 4, display: "flex", gap: 6, flexWrap: "wrap" }}>
                {[
                  x.client && `${x.clientType ? x.clientType + " " : ""}${x.client}`,
                  x.firstDate,
                  x.tripletCount > 1 ? `${x.tripletCount} трип.` : null,
                  x.hasBarter && "🔄 бартер",
                ]
                  .filter(Boolean).map((it, i) => <span key={i}>{it}</span>)}
                {x.lastDate && x.rawLastDate !== x.rawDate && (
                  <span style={{ opacity: 0.5, fontSize: fs(10) }}>· обновлено {x.lastDate}</span>
                )}
                {x.category && (
                  <span style={{ opacity: 0.45, fontSize: fs(10) }}>· {x.category}</span>
                )}
              </div>
              <AreaChips s={s} areas={x.areas} />
              {x.tripletCount > 1 && <BreakdownChips s={s} breakdown={x.breakdown} />}
            </div>
            <StatusTag s={s} status={x.status} />
          </div>
        </div>
      ))}
    </div>
  );
}
