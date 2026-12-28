// Nexus: what «Все дела» keeps beside the week: the closed tasks and the feed for the phone's calendar.
import { catName } from '../shell/logic.js'
import { Icon } from '../shell/Brain.jsx'
import { categoryIcon } from "./categoryIcons.js";
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptTasks } from "../adapters";
import { apiGet } from "../api";
import { fs } from "../theme.js";
import { Empty, ErrorBox, Pill, PrioDot } from "../ui/primitives.jsx";

// ═══════════════════════════════════════════════════════════════
// NEXUS — TASKS
// ═══════════════════════════════════════════════════════════════

// the category as a word with its icon, in the line under the name
function CategoryMark({ name }) {
  const I = categoryIcon(name);
  return <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}><I size={fs(13)} weight="duotone" aria-hidden="true" />{name}</span>;
}

// Apple Календарь: отдельный фид только с задачами Nexus (уведомления на телефоне, ADR-0047).
// Ссылка секретная: не показываем, не пишем в консоль и никуда не сохраняем — берём по тапу и сразу отдаём системе.
export function CalendarLink({ s }) {
  const [state, setState] = useState("idle"); // idle | busy | copied | error
  const fetchUrl = async () => (await apiGet("/api/booking/nexus-feed-url")).url;
  const connect = async () => {
    setState("busy");
    try {
      window.location.href = await fetchUrl(); // webcal:// → iOS предлагает подписку
      setState("idle");
    } catch { setState("error"); }
  };
  const copy = async () => {
    setState("busy");
    try {
      await navigator.clipboard.writeText(await fetchUrl());
      setState("copied");
    } catch { setState("error"); }
  };
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="pills tabrow">
        <Pill s={s} onClick={state === "busy" ? undefined : connect}>Подключить Apple Календарь</Pill>
        <Pill s={s} onClick={state === "busy" ? undefined : copy}>Скопировать ссылку</Pill>
      </div>
      {state === "copied" && <div style={{ fontSize: fs(12), opacity: 0.7 }}>Ссылка скопирована. Никому её не показывай.</div>}
      {state === "error" && <div style={{ fontSize: fs(12), color: s.red }}>Не получилось, попробуй ещё раз.</div>}
    </div>
  );
}

export function ClosedTasks({ s, openTask }) {
  const { data, loading, error, refetch } = useApi("/api/tasks?filter=done");
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const list = adaptTasks(data);
  if (!list.length) return <Empty s={s} title="Пусто" text="Закрытых задач нет." />;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {list.map((t) => (
        <div key={t.id} className="task glass done" onClick={() => openTask(t)} style={{ cursor: "pointer" }}>
          <div className="body">
            <div className="title">{t.title}</div>
            <div className="meta">
              {t.date && <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><Icon name="cal" /><span>{t.date}</span></span>}
              {t.cat && <CategoryMark name={catName(t.cat)} />}
              <span>{t.status === "cancelled" ? "✕ отменено" : "✓ сделано"}</span>
            </div>
          </div>
          <PrioDot s={s} prio={t.prio} />
        </div>
      ))}
    </div>
  );
}
