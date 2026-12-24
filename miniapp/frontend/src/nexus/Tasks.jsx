// Nexus: tasks tab.
import { catName } from '../shell/logic.js'
import { Icon } from '../shell/Brain.jsx'
import { categoryIcon } from "./categoryIcons.js";
import { useEffect, useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptTasks } from "../adapters";
import { apiGet } from "../api";
import { Bell } from "lucide-react";
import { fs } from "../theme.js";
import { Empty, ErrorBox, Pill, PrioDot } from "../ui/primitives.jsx";

// ═══════════════════════════════════════════════════════════════
// NEXUS — TASKS
// ═══════════════════════════════════════════════════════════════

// Apple Календарь: отдельный фид только с задачами Nexus (уведомления на телефоне, ADR-0047).
// Ссылка секретная: не показываем, не пишем в консоль и никуда не сохраняем — берём по тапу и сразу отдаём системе.
// the category as a word with its icon, in the line under the name
function CategoryMark({ name }) {
  const I = categoryIcon(name);
  return <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}><I size={fs(13)} weight="duotone" aria-hidden="true" />{name}</span>;
}

function AppleCalendarButton({ s }) {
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
    <div style={{ marginTop: 18, display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="pills tabrow">
        <Pill s={s} onClick={state === "busy" ? undefined : connect}>Подключить Apple Календарь</Pill>
        <Pill s={s} onClick={state === "busy" ? undefined : copy}>Скопировать ссылку</Pill>
      </div>
      {state === "copied" && <div style={{ fontSize: fs(12), opacity: 0.7 }}>Ссылка скопирована. Никому её не показывай.</div>}
      {state === "error" && <div style={{ fontSize: fs(12), color: s.red }}>Не получилось, попробуй ещё раз.</div>}
    </div>
  );
}

export function NxTasks({ s, openTask, taskClosedSig }) {
  const [f, setF] = useState("active");
  const { data, loading, error, refetch } = useApi(`/api/tasks?filter=${f}`, [f]);
  const list = loading || error ? [] : adaptTasks(data);
  // Закрытие задачи из шита (done/cancel): в фильтрах где задача после закрытия
  // исчезает — проигрываем exit-анимацию, затем refetch. Иначе просто refetch.
  const [removing, setRemoving] = useState({});
  useEffect(() => {
    if (!taskClosedSig?.id) return;
    const id = taskClosedSig.id;
    if (f === "active" || f === "overdue") {
      setRemoving((p) => ({ ...p, [id]: true }));
      const tmo = setTimeout(() => {
        setRemoving((p) => { const n = { ...p }; delete n[id]; return n; });
        refetch();
      }, 300);
      return () => clearTimeout(tmo);
    }
    refetch();
  }, [taskClosedSig]);  // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="page-title" style={{ marginBottom: 10 }}>Задачи</div>
      <div className="pills tabrow" style={{ marginBottom: 10 }}>
        {[["all","Все"],["active","Активные"],["overdue","Просрочено"],["done","Закрытые"]].map(([k,l]) => (
          <Pill key={k} s={s} active={f === k} onClick={() => setF(k)}>{l}</Pill>
        ))}
      </div>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && list.length === 0 && (
        f === "overdue"
          ? <Empty s={s} title="Чисто" text="Просроченных задач нет." />
          : f === "done"
          ? <Empty s={s} title="Пусто" text="Закрытых задач нет." />
          : f === "all"
          ? <Empty s={s} title="Пусто" text="Задач нет." />
          : <Empty s={s} title="Чилл" text="Активных задач нет." />
      )}
      {!loading && !error && list.map((t) => (
        <div key={t.id} className={`task glass${(t.status === "done" || t.status === "cancelled" || t.doneToday) ? " done" : ""}${removing[t.id] ? " removing" : ""}`} onClick={() => !removing[t.id] && openTask(t)} style={{ cursor: "pointer" }}>
          <div className="body">
            <div className="title">{t.title}</div>
            <div className="meta">
              {t.date && (
                <span style={{ color: t.status === "overdue" ? s.red : undefined, display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <Icon name="cal" /><span>{t.date}{t.deadlineTime ? ` ${t.deadlineTime}` : ""}</span>
                </span>
              )}
              {(t.reminderTime || t.reminderDate) && (
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <Bell size={fs(12)} /><span>{[t.reminderDate, t.reminderTime].filter(Boolean).join(" ")}</span>
                </span>
              )}
              {t.rpt && <span>{t.rpt}</span>}
              {t.cat && <CategoryMark name={catName(t.cat)} />}
              {t.status === "done" && <span>✓ сделано</span>}
              {t.status === "cancelled" && <span>✕ отменено</span>}
              {t.doneToday && t.status !== "done" && (
                <span>✓ сегодня{t.nextDate ? `, следующий раз ${t.nextDate}` : ""}</span>
              )}
            </div>
          </div>
          <PrioDot s={s} prio={t.prio} />
        </div>
      ))}
      <AppleCalendarButton s={s} />
    </div>
  );
}
