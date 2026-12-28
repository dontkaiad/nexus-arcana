import { useUndone } from "./data/undo.js";
import './newdesign.css'
import './shell/shell.css'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useOnce } from "./once.js";
import { apiGet, apiPost } from "./api";
import { act } from "./data/act.js";
import { notify } from "./data/notice.js";
import { forgetUnused, load, patch, refreshShown, useData, useKeptFresh } from "./data/store.js";
import ErrorBoundary from "./components/ErrorBoundary.jsx";
import { B } from "./theme.js";
import { Sky } from "./sky/Sky.jsx";
import { Twins } from "./twins/Twins.jsx";
import { moment } from "./twins/moments.js";
import { dayPhase, nightPhase, ownerNow } from "./sky/timeOfDay.js";
import { onOwnerOffset, ownerOffset, rememberOwnerOffset } from "./sky/ownerClock.js";
import { applyTokens, palette, theme } from "./tokens.js";
import { useOfflineQueue } from "./hooks/useOfflineQueue.js";
import { Sheet } from "./ui/primitives.jsx";
import { TaskCard } from "./shell/TaskCard.jsx";
import { Toast } from "./shell/Toast.jsx";
import { GrimoireDetail } from "./arcana/GrimoireDetail.jsx";
import { SessionDetail } from "./arcana/SessionDetail.jsx";
import { RitualDetail } from "./arcana/RitualDetail.jsx";
import { ClientDetail } from "./arcana/ClientDetail.jsx";
import { ARCANA_ADD, NEXUS_ADD, QuickAdd } from "./sheets/QuickAdd.jsx";
import { AdhdSheet } from "./sheets/Profile.jsx";
import { FAB_TITLE, QuickForm } from "./sheets/QuickForm.jsx";
import { Header } from "./shell/Header.jsx";
import { DayGrid, Loose, useDayDrag } from "./shell/DayGrid.jsx";
import { dayCards, stepsLeft, ticksOf, weekCards, withPending } from "./shell/moduleSteps.js";
import { move as moveCard, tick as tickSteps } from "./shell/moduleActs.js";
import { ModuleCard } from "./shell/ModuleCard.jsx";
import { outboxList } from "./outbox.js";
import { useDesk } from "./shell/desk.js";
import { typing } from "./shell/typing.js";
import { createSwipe, scrollsSideways } from "./shell/sides.js";
import { byHour, clock, daysOn, dropAt, LATE, moveBody, nowOn, place } from "./shell/dayGrid.js";
import { MoonCard } from "./shell/MoonCard.jsx";
import { StreakCard } from "./shell/StreakCard.jsx";
import { Strip, Waiting } from "./shell/Waiting.jsx";
import { Line } from "./shell/Line.jsx";
import { Brain, Rail } from "./shell/Brain.jsx";
import { LABELS, SECTIONS } from "./shell/registry.jsx";
import { parseLine } from "./shell/logic.js";
import { useNav } from "./shell/nav.js";
import { useWide } from "./shell/useWide.js";
import { TitleSlot } from "./shell/titleSlot.js";

// Единый вход на всю инфраструктуру: core.heylark.dev должен требовать
// логин так же, как остальные *.heylark.dev. Внутри настоящего Telegram
// Mini App initData доступен синхронно ещё до первого рендера (main.jsx
// зовёт Telegram.WebApp.ready() до ReactDOM.render) — так что просто
// открыть приложение можно всегда, когда оно реально запущено из Telegram.
//
// Если initData нет (обычный браузер, зашли на core.heylark.dev напрямую) —
// первый заход редиректим на единый логин. После возврата оттуда initData
// всё равно не появится (это не Telegram) — но к этому моменту уже должна
// стоять hl_session-кука на .heylark.dev, а /api/* её тоже принимает
// (auth.py: current_user_id), fetch на том же домене шлёт cookie сама. Так
// что второй раз НЕ редиректим — рендерим приложение и даём /api-запросам
// пройти по куке; sessionStorage-флаг только гасит петлю редиректа.
export default function AppGate() {
  // Dev-режим (vite dev, вне Telegram) подставляет initData через env — тот же
  // fallback, что уже использует api.js для заголовка X-Telegram-Init-Data.
  const hasInitData = typeof window !== "undefined" &&
    !!(window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA);
  const alreadyTriedLogin = typeof window !== "undefined" && sessionStorage.getItem("hl_login_attempt") === "1";

  useEffect(() => {
    if (hasInitData || alreadyTriedLogin || typeof window === "undefined") return;
    sessionStorage.setItem("hl_login_attempt", "1");
    const next = encodeURIComponent(window.location.origin + window.location.pathname + window.location.search);
    window.location.replace("https://login.heylark.dev/?next=" + next);
  }, [hasInitData, alreadyTriedLogin]);

  if (!hasInitData && !alreadyTriedLogin) {
    return null; // редирект на login.heylark.dev уже запущен
  }

  return <AppShell />;
}

// what «не сейчас» was said to today: the card comes back another day
const SNOOZE = "hl_waiting_later";
const readSnoozed = (day) => {
  try { const v = JSON.parse(localStorage.getItem(SNOOZE)); return v?.day === day ? v.keys : []; } catch { return []; }
};

function AppShell() {
  // Начальный вид без анимации: /arcana → Night, всё остальное → Day.
  const [isN, setIsN] = useState(() => window.location.pathname === "/arcana");
  useEffect(() => { window.setTab?.(isN); }, [isN]);
  const { nav, go, back } = useNav();
  const wide = useWide();
  const { tab, section, open } = nav;
  const mode = isN ? "arcana" : "nexus";
  const sections = SECTIONS[mode];

  // the sky lives outside React (sky/engine.js); these are its handles
  const skyRef = useRef(null);
  const contentRef = useRef(null);
  const carrier = useRef(null);        // the twins hold the sun and the moon (twins/stage.js)
  const headerRef = useRef(null);
  // the page scrolls inside .app-scroll: focused once, so arrows and space work without a click
  const scrollRef = useRef(null);
  useEffect(() => { scrollRef.current?.focus({ preventScroll: true }); }, []);
  useEffect(() => { if (scrollRef.current) scrollRef.current.scrollTop = 0; }, [tab, section, mode]);
  const offline = useOfflineQueue();

  // the transition passed its middle: the screens change under the sunk cards
  const landing = useRef(null);        // where the other mode opens, when a screen sends there
  const onNight = useCallback((toN) => {
    const path = toN ? "/arcana" : "/nexus";
    if (window.location.pathname !== path) window.history.pushState({ depth: 0 }, "", path);
    setIsN(toN);
    go(landing.current || {}, path);
    landing.current = null;
  }, [go]);

  // two fingers sideways on a trackpad: to the other side, with the whole flight
  useEffect(() => {
    const swipe = createSwipe();
    const onWheel = (e) => {
      if (e.ctrlKey || scrollsSideways(e.target)) return;
      const to = swipe({ dx: e.deltaX, dy: e.deltaY, at: performance.now(), night: isN });
      if (to !== null) skyRef.current?.goTo(to);
    };
    window.addEventListener("wheel", onWheel, { passive: true });
    return () => window.removeEventListener("wheel", onWheel);
  }, [isN]);

  // «Назад» through a change of mode: no animation, as the browser does it
  useEffect(() => {
    const onPop = () => {
      const toArcana = window.location.pathname === "/arcana";
      skyRef.current?.jump(toArcana);
      setIsN(toArcana);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // ── what the first screen is made of ───────────────────────────────────
  const dayPath = `/api/day?mode=${mode}`;
  const sectionsPath = `/api/sections?mode=${mode}`;
  const indexPath = `/api/search-index?mode=${mode}`;
  const { data: day, error: dayError } = useData(dayPath);
  const { data: numbers } = useData(sectionsPath);
  const [wantIndex, setWantIndex] = useState(false);
  // the place beside a section's title, for what the section puts there
  const [titleSlot, setTitleSlot] = useState(null);
  const { data: index, error: indexError } = useData(wantIndex ? indexPath : null);
  // the city may be changed in the bot while the tab stays open; `tip=0`, so no model is asked
  const { data: weather } = useData(WEATHER);
  useKeptFresh(WEATHER, 10 * 60 * 1000);
  // what still hangs in a module today, by the parts of the day: the menu says it, a tick changes it at once
  const { data: steps } = useData(isN ? null : "/api/today/modules");
  useKeptFresh(isN ? null : "/api/today/modules", 5 * 60 * 1000);
  const care = (steps?.modules || []).find((m) => m.module === "atelier");
  const left = care ? stepsLeft(withPending(care.items, "atelier", steps.day, outboxList())) : null;
  // the cards of the modules stand in the plan beside the tasks (ADR-0063): built from their answer, nothing is copied
  const plan = useMemo(() => {
    const cards = isN ? [] : dayCards(steps, day?.date, outboxList());
    return cards.length && day ? [...day.plan, ...cards].sort(byHour(false)) : day?.plan || [];
  }, [day, steps, isN]);
  const notes = left?.said ? { at: left.said } : {};
  const counts = { ...numbers?.counts, at: left?.total, day: plan.filter((x) => !x.done).length };
  // the owner's hour: rechecked each minute and when a screen brings her offset
  const [hour, setHour] = useState(() => ownerNow(ownerOffset()).hour);
  useEffect(() => {
    const tick = () => setHour(ownerNow(ownerOffset()).hour);
    const timer = setInterval(tick, 60000);
    const off = onOwnerOffset(tick);
    return () => { clearInterval(timer); off(); };
  }, []);
  // another day leafed to in the plan: only the grid shows it, all the rest of the screen stays of today
  const [off, setOff] = useState(0);
  useEffect(() => { setOff(0); }, [mode]);
  // her day turns at four in the morning, not at midnight: till then the plan is still the one of the evening
  const base = !day ? null : isN ? day.night || day.date : hour < 4 ? daysOn(ownerNow(ownerOffset()).date, -1) : day.date;
  const viewDay = base && (off || (!isN && base !== day.date)) ? daysOn(base, off) : null;
  const viewPath = viewDay ? `/api/day/plan?mode=${mode}&day=${viewDay}` : dayPath;
  const { data: other, error: otherError } = useData(viewDay ? viewPath : null);
  const { data: ahead } = useData(viewDay && off > 0 && !isN ? `/api/week/modules?start=${viewDay}` : null);
  const shownPlan = useMemo(() => (viewDay ? [...(other?.plan || []), ...(off ? weekCards(ahead, outboxList())[viewDay] || [] : dayCards(steps, viewDay, outboxList()))].sort(byHour(isN)) : plan), [viewDay, off, other, ahead, steps, plan, isN]);
  const reload = useCallback(() => { load(dayPath); if (viewPath !== dayPath) load(viewPath); load(sectionsPath); }, [dayPath, viewPath, sectionsPath]);
  // what was changed inside a section shows on return
  useEffect(() => { if (!section && !open) reload(); }, [section, open, reload]);
  // the sky takes the owner's time zone from here instead of asking again
  useEffect(() => { rememberOwnerOffset(day?.tz_offset); }, [day]);

  const weatherKind = weather?.kind || "clear";
  const dp = dayPhase(hour);
  const np = nightPhase(hour);
  const scene = useMemo(() => ({ dayPhase: dp, nightPhase: np, weather: weatherKind }), [dp, np, weatherKind]);
  const sky = useMemo(() => theme(palette(isN, dp, np)), [isN, dp, np]);
  useLayoutEffect(() => {
    // both sets (--nx-*, --ar-*); the one on screen goes last and owns the shared tokens
    applyTokens(!isN, palette(!isN, dp, np));
    applyTokens(isN, palette(isN, dp, np));
  }, [isN, dp, np]);

  // ── «Ждёт тебя» ────────────────────────────────────────────────────────
  const [later, setLater] = useState({ day: null, keys: [] });
  const today = day?.date;
  const snoozed = later.day === today ? later.keys : readSnoozed(today);
  const [gone, setGone] = useState([]);          // answered in this visit
  useUndone(() => setGone([]));
  const cards = (day?.waiting || []).filter((c) => !gone.includes(c.key) && !snoozed.includes(c.key));

  const answer = async (card, action) => {
    if (action.run) { await action.run(); return; }
    if (!action.path) {
      const keys = [...snoozed, card.key];
      try { localStorage.setItem(SNOOZE, JSON.stringify({ day: today, keys })); } catch { /* приватный режим */ }
      setLater({ day: today, keys });
      moment("later");
      return;
    }
    setGone((g) => [...g, card.key]);
    if (!await act(action.path, action.body)) { setGone((g) => g.filter((k) => k !== card.key)); return; }
    moment(action === card.no ? "no" : "yes");
    reload();
  };

  // ── «План» ─────────────────────────────────────────────────────────────
  const next = plan.find((x) => !x.done);
  const undated = day?.undated || [];
  const [streakOpen, setStreakOpen] = useState(false);
  const closeStreak = useCallback(() => setStreakOpen(false), []);
  const [moonOpen, setMoonOpen] = useState(false);
  const closeMoon = useCallback(() => setMoonOpen(false), []);

  const send = async (path, change, body, also = []) => {
    const saved = await act(path, body, [[viewPath, change], ...also]);
    if (saved) reload();
    return !!saved;
  };
  const toggle = async (item, also) => {
    const done = !item.done;
    if (item.source === "module") {
      if (await tickSteps(item, ticksOf(item), done)) moment("tick", { done, plan: plan.map((x) => (x.id === item.id ? { ...x, done } : x)) });
      return;
    }
    const base = item.source === "work" ? "/api/arcana/works" : "/api/tasks";
    const first = done && !isN && day?.streak && !day.streak.today;
    const ok = await send(`${base}/${item.id}/${done ? "done" : "reopen"}`,
      (d) => ({ ...d, plan: d.plan.map((x) => (x.id === item.id ? { ...x, done } : x)) }), undefined, also);
    if (ok) moment("tick", { done, plan: plan.map((x) => (x.id === item.id ? { ...x, done } : x)) });
    if (ok && first) { await load(dayPath); setStreakOpen(true); }
  };
  // the grid of the day: where a thing was dropped, how long it became, what was written on an empty place
  const [draft, setDraft] = useState(null);
  const minuteNow = () => { const n = ownerNow(ownerOffset()); return nowOn(n.hour, n.minute, isN || LATE); };
  const [nowMin, setNowMin] = useState(minuteNow);
  useEffect(() => {
    const tick = () => setNowMin(minuteNow());
    tick();
    const timer = setInterval(tick, 30000);
    return () => clearInterval(timer);
  }, [day, isN]);
  const gridDay = viewDay || base;                       // her night of yesterday goes on after midnight
  const isAhead = (start) => (off ? off > 0 : start > nowMin);
  const leafTo = (n) => { setDraft(null); setOff(n); };
  const works = "/api/arcana/works";
  const dnd = useDayDrag(async ({ kind, item, start, dur }) => {
    if (kind === "new") { setDraft({ start, dur }); return; }
    if (item.source === "module") {                      // only this day; at its usual hour nothing is kept
      const time = clock(start);
      if (time !== item.time) await moveCard(item, time === item.usual ? null : time);
      return;
    }
    const path = `${isN ? works : "/api/tasks"}/${item.id}/edit`;
    const inDay = (d, fields) => ({ ...d, loose: (d.loose || []).filter((x) => x.id !== item.id), undated: (d.undated || []).filter((x) => x.id !== item.id),
      plan: [...d.plan.filter((x) => x.id !== item.id), { ...item, ...(d.plan.find((x) => x.id === item.id) || {}), ...fields }]
        .sort(byHour(isN)) });
    if (kind === "length") {
      if (dur === item.dur) return;
      if (isN) await send(`${works}/${item.id}/duration`, (d) => inDay(d, { dur }), { duration_min: dur });
      else await send(path, (d) => inDay(d, { dur }), { duration_min: dur, explicit_duration: true });
      return;
    }
    const to = dropAt(start, gridDay);
    if (to.time === item.time) return;
    const body = isN ? { date: to.date, deadline_time: to.time } : moveBody(item, to, gridDay, isAhead(start));
    if (await send(path, (d) => inDay(d, isN ? { time: to.time, date: to.date } : { time: to.time, late: to.date !== gridDay, date: to.date !== gridDay || item.late ? to.date : item.date || today }), body) && !item.date) moment("taken");
  }, isN);
  const addAt = async (title, start, dur) => {
    const { date, time } = dropAt(start, gridDay);
    const ahead = isAhead(start - 1);
    const saved = isN
      ? await act(works, { title, date, deadline_time: time, duration_min: dur, ...(ahead ? { reminder_date: date, reminder_time: time } : {}) })
      : await act("/api/tasks", { title, date: `${date}T${time}:00`, duration_min: dur, ...(ahead ? { reminder_min: 0 } : {}) });
    if (!saved) return false;
    moment("added");
    await load(viewPath);
    return true;
  };

  // ── moving around ──────────────────────────────────────────────────────
  const show = (type, payload) => go({ tab, section, open: { type, payload } });
  const openSection = (key) => go(wide ? { section: key } : { tab: "brain", section: key });
  const home = () => go({});
  const openPlanItem = (x) => { moment("task"); show(["work", "module"].includes(x.source) ? x.source : "task", x); };
  const openClientFromPeople = (cid) => {
    if (!isN) skyRef.current?.goTo(true);
    show("client", { id: String(cid) });
  };
  const openPracticeKeys = () => {
    landing.current = wide ? { section: "za" } : { tab: "brain", section: "za" };
    skyRef.current?.goTo(true);
  };
  const openCard = (card) => {
    const to = card.open || {};
    if (to.task) show("task", to.task);
    else if (to.session) show("session", to.session);
    else if (to.section) openSection(to.section);
  };
  // a press on a notification of the computer: the card of that thing, over whatever is on the screen
  const openFromDesk = async (id) => {
    let item = plan.find((x) => x.id === id && x.source === "task");
    try { item ||= await apiGet(`/api/day/task/${id}`); } catch { notify("Дело не открылось: его уже нет или нет сети"); return; }
    if (open?.payload?.id === id && open.type === "task") return;
    // an unfinished text is not thrown away: the other card waits for a press
    if (open && typing()) notify(`Напоминание: ${item.title}`, () => show("task", item), { label: "Открыть" });
    else show("task", item);
  };
  const desk = useDesk({ wide, onOpen: openFromDesk, onChanged: refreshShown, day: isN ? null : day });
  const allCards = desk.card ? [desk.card, ...cards] : cards;
  const [sessChangedSig, setSessChangedSig] = useState(0);
  const [personId, setPersonId] = useState(null);
  const ctx = { titleSlot, wide,
    s: sky, close: back, sessChangedSig, personId, openClientFromPeople, openPracticeKeys,
    openAdhd: () => show("adhd"), openClient: (c) => show("client", c), openSession: (x) => show("session", x),
    openRitual: (r) => show("ritual", r), openGrimoire: (g) => show("grimoire", g), openWork: (w) => show("work", w),
    openTask: (t) => show("task", t), openItem: openPlanItem, toggle,
  };

  // ── writing ────────────────────────────────────────────────────────────
  const [writing, setWriting] = useState(false);
  const [writeError, setWriteError] = useState("");
  const writeKey = useRef({ line: "", key: "" });   // the same line sent again after an error is the same record
  const write = useOnce(async (line) => {
    if (writeKey.current.line !== line) writeKey.current = { line, key: crypto.randomUUID() };
    const once = { idempotencyKey: writeKey.current.key };
    const { title, date: written, time } = parseLine(line, today || ownerNow(ownerOffset()).date);
    // «at two» written in the evening is this coming night, not the one that has passed
    const date = isN && time && written === today && base === today ? dropAt(place(time, true), today).date : written;
    setWriting(true);
    setWriteError("");
    let created = null;
    try {
      if (isN) {
        created = await apiPost("/api/arcana/works", { title, date, ...(time ? { deadline_time: time } : {}) }, once);
      } else {
        const body = { title, date: time ? `${date}T${time}:00` : date };
        // a time still ahead gets its reminder, as in the bot
        const at = new Date(`${date}T${time || "00:00"}:00Z`).getTime() - ownerOffset() * 3600000;
        created = await apiPost("/api/tasks", time && at > Date.now() + 60000 ? { ...body, reminder_min: 0 } : body, once);
      }
    } catch (e) {
      if (!e.queued) {
        setWriteError("Не записалось. Текст на месте, попробуй ещё раз");
        setWriting(false);
        return false;
      }
    }
    writeKey.current = { line: "", key: "" };
    setWriting(false);
    // written: the line is free at once, the screen catches up behind it
    const caughtUp = load(dayPath);
    load(sectionsPath);
    if (wantIndex) load(indexPath);
    // on the computer the new thing opens on the left, ready to be looked at
    if (wide && !section && date === today && created?.id) {
      caughtUp.then(() => show(isN ? "work" : "task", { id: String(created.id), source: isN ? "work" : "task", title, time, date, done: false, subtasks: [], cat: "", prio: "", repeat: "" }));
    }
    return true;
  });
  const kinds = (isN ? ARCANA_ADD : NEXUS_ADD).filter((k) => k.key !== (isN ? "work" : "task"));

  // ── the screens ────────────────────────────────────────────────────────
  const current = sections.find((x) => x.key === section);
  const title = !wide && current ? current.label
    : !wide && tab === "brain" ? (isN ? "Практика" : "Мозг")
    : !wide && tab === "add" ? "Записать"
    : isN ? "Arcana" : "Nexus";
  const phoneSub = tab === "add" ? "Можно одной фразой" : isN ? "Всё о твоей практике" : "Всё, что ты помнишь и знаешь";
  const emblem = wide || tab === "day";

  const near = { [-1]: isN ? "Прошлая ночь" : "Вчера", 0: isN ? "Эта ночь" : "План", 1: isN ? "Следующая ночь" : "Завтра" };
  const dayCard = near[off] || other?.label || "";
  const empty = !viewDay ? undefined : other ? "Дел нет" : otherError ? "Не загрузилось, попробуй ещё раз" : "Секунду";
  const planBlock = (
    <DayGrid key={mode} title={dayCard} empty={empty} off={off} onLeaf={leafTo} night={isN} items={shownPlan} now={off ? -1 : nowMin} wide={wide} selected={open?.payload?.id} dnd={dnd} draft={draft} onDraft={setDraft}
      onAdd={addAt} onToggle={toggle} onOpen={openPlanItem} />
  );
  const waiting = <Waiting cards={allCards} answered={gone.length + snoozed.length} onAnswer={answer} onOpen={openCard} />;
  const skeleton = <section className="glass card skeleton" aria-busy="true"><i /><i /><i /></section>;
  const loadFailed = (
    <section className="glass card">
      <p>Не получилось загрузить день.</p>
      <button type="button" className="btn" onClick={reload}>Повторить</button>
    </section>
  );
  const dayBody = day ? planBlock : dayError ? loadFailed : skeleton;

  // on the computer a thing of the day opens on the left, in place of «Ждёт тебя»; the plan does not move
  const inPanel = wide && !section && ["task", "work", "session", "module"].includes(open?.type);
  const loose = day ? <Loose items={day.loose || day.undated || []} dnd={dnd} onOpen={openPlanItem} /> : null;
  const beside = inPanel || !day || (day?.loose || day?.undated || []).length > 0 || allCards.length > 0;
  const detail = () => {
    const x = open?.payload;
    if (!x) return null;
    if (open.type === "task" || open.type === "work") {
      return (
        <TaskCard key={x.id || x.payload?.id} type={open.type} payload={x} item={shownPlan.find((p) => p.id === x.id && (p.source === "work") === (open.type === "work"))}
          today={today} shownDay={viewDay || today} planTimes={shownPlan.map((p) => p.time)} dayPath={viewPath} onClose={back} />
      );
    }
    if (open.type === "module") return <ModuleCard key={x.id} opened={x} today={today} planTimes={plan.map((p) => p.time)} />;
    if (open.type === "session") return <SessionDetail s={sky} id={x.id} slug={x.slug || x.id} />;
    return null;
  };
  const heading = open?.type === "module" ? open.payload.title : open?.type === "task" || open?.type === "work" ? open.payload?.title || open.payload?.payload?.title : "";

  const sheetTitle = {
    task: heading || "Задача", module: heading, work: "Работа", session: "Расклад", ritual: "Ритуал", client: "Клиент", grimoire: "Гримуар",
    adhd: "СДВГ-профиль", add: "Добавить", form: FAB_TITLE[open?.payload] || "",
  }[open?.type];
  const closeSheet = () => {
    if (open?.type === "session") setSessChangedSig((x) => x + 1);
    back();
  };

  // a section that breaks takes down only itself
  const sectionScreen = current && (
    <ErrorBoundary section label={current.key} key={`${mode}-${current.key}`} onRetry={forgetUnused}>
      <TitleSlot.Provider value={wide ? null : titleSlot}><div className="section-body"><Draw render={current.render} ctx={ctx} /></div></TitleSlot.Provider>
    </ErrorBoundary>
  );

  let screen;
  if (wide) {
    screen = (
      <div className="desk">
        <Rail night={isN} sections={sections} counts={counts} notes={notes} current={section} onHome={home} onOpen={openSection} onDesk={desk.turnOn} />
        <div className="topline">
          <Line night={isN} items={index?.items} labels={LABELS} kinds={kinds} busy={writing} error={writeError}
            onFocus={() => { setWantIndex(true); moment("add"); }} onWrite={write}
            onHit={(h) => openSection(h.section)} onKind={(k) => show("form", k)} />
        </div>
        {current ? (
          <div className="mid wide">
            <Strip next={next} waiting={cards.length} onHome={home} />
            <section className="section-card" aria-label={current.label}>
              <div className="top">
                <h2>{current.label}</h2>
                <span ref={setTitleSlot} className="title-slot" />
                <button type="button" className="x" aria-label="Закрыть" onClick={home}>×</button>
              </div>
              {sectionScreen}
            </section>
          </div>
        ) : (
          <div className={`mid ${beside ? "two" : ""}`}>
            {/* what is to be done stands by the menu; what can be taken, waits or is open, beside it */}
            <div className="col">{dayBody}</div>
            {beside && <div className="col">
              {inPanel ? (
                <section className="glass card panel">
                  <div className="top"><h2>{heading || "Расклад"}</h2><button type="button" className="x" aria-label="Закрыть" onClick={back}>×</button></div>
                  <div className="panel-body">{detail()}</div>
                </section>
              ) : waiting}
              {!inPanel && loose}
            </div>}
          </div>
        )}
      </div>
    );
  } else if (current) {
    screen = (
      <>
        {sectionScreen}
      </>
    );
  } else if (tab === "brain") {
    screen = (
      <Brain failed={indexError && !index ? () => load(indexPath) : null} night={isN} sections={sections} counts={counts} notes={notes} items={index?.items} labels={LABELS}
        onFocus={() => setWantIndex(true)} onOpen={openSection} />
    );
  } else if (tab === "add") {
    screen = <Add night={isN} kinds={kinds} busy={writing} error={writeError} onKind={(k) => show("form", k)}
      onWrite={async (line) => { const ok = await write(line); if (ok) go({}); return ok; }} />;
  } else {
    screen = <>{waiting}{dayBody}{loose}</>;
  }

  return (
    <div className={`app-shell-root ${isN ? "night" : "day"}`} style={{ fontFamily: B }}>
      <Sky night={isN} scene={scene} engineRef={skyRef} contentRef={contentRef} headerRef={headerRef} onNight={onNight} carrier={carrier} />
      <Twins night={isN} carrier={carrier} scrollRef={scrollRef} section={section} tab={tab} header={!section}
        day={day} wide={wide} hour={hour} weather={weatherKind} />

      <div className="app-shell">
        <div ref={scrollRef} className="app-scroll" tabIndex={-1}>
          <header ref={headerRef} className={`app-header${!wide && current ? " short" : ""}`}>
            <Header night={isN} title={title} emblem={emblem}
              sub={emblem ? day?.label : current ? null : phoneSub} weather={weather}
              onBack={!wide && current ? back : null} backLabel={`Назад: ${isN ? "Практика" : "Мозг"}`}
              streak={emblem && !isN ? day?.streak : null} onStreak={() => { moment("streak"); setStreakOpen(true); }}
              moon={emblem && isN ? day?.moon : null} onMoon={() => { moment("moon"); setMoonOpen(true); }}
              waiting={(offline.queued > 0 || !offline.online) && (
                <button type="button" className="chip-offline" onClick={() => offline.flushNow()}
                  title={offline.online ? "Отправить отложенные записи" : "Нет сети, записи в очереди"}>
                  Не отправлено: {offline.queued}
                </button>
              )}>
              {!wide && current && <span ref={setTitleSlot} className="title-slot" />}
            </Header>
          </header>

          <main ref={contentRef} className="app-content">
            {screen}
          </main>
        </div>

        {!wide && (
          <nav className="app-nav glass" aria-label="Разделы">
            {[["day", isN ? "Ночь" : "День"], ["brain", isN ? "Практика" : "Мозг"]].map(([k, label]) => (
              <button key={k} type="button" aria-current={tab === k ? "page" : undefined} onClick={() => go({ tab: k })}>{label}</button>
            ))}
            <button type="button" className="add" aria-label="Добавить" aria-current={tab === "add" ? "page" : undefined}
              onClick={() => go({ tab: "add" })}>+</button>
          </nav>
        )}
      </div>

      <Sheet s={sky} managed open={!!open && !inPanel} onClose={closeSheet} title={sheetTitle}>
        {["task", "work", "session", "module"].includes(open?.type) && detail()}
        {open?.type === "adhd" && <AdhdSheet s={sky} open />}
        {open?.type === "client" && open.payload?.id && (
          <ClientDetail s={sky} id={open.payload.id} onOpenPerson={(pid) => { setPersonId(pid); go(wide ? { section: "ppl" } : { tab: "brain", section: "ppl" }); }} />
        )}
        {open?.type === "ritual" && open.payload?.id && <RitualDetail s={sky} id={open.payload.id} />}
        {open?.type === "grimoire" && open.payload?.id && <GrimoireDetail s={sky} id={open.payload.id} />}
        {open?.type === "add" && <QuickAdd s={sky} actions={isN ? ARCANA_ADD : NEXUS_ADD} onPick={(k) => show("form", k)} />}
        {open?.type === "form" && (
          <QuickForm s={sky} kind={open.payload} botType={mode} onDone={() => { back(); reload(); }} />
        )}
      </Sheet>

      <Toast />
      {moonOpen && day?.moon && <MoonCard moon={day.moon} onClose={closeMoon} />}
      {streakOpen && day?.streak && <StreakCard streak={day.streak} onClose={closeStreak} />}
    </div>
  );
}

const WEATHER = "/api/weather?tip=0";

// the section's own render runs inside its boundary
const Draw = ({ render, ctx }) => render(ctx);

// the phone's «+»: one line for a new thing, the other kinds of record under it
function Add({ night, kinds, busy, error, onWrite, onKind }) {
  const [text, setText] = useState("");
  const submit = async (e) => {
    e.preventDefault();
    const line = text.trim();
    if (line && !busy && await onWrite(line)) setText("");
  };
  return (
    <>
      <form className="glass card" onSubmit={submit}>
        <h2>{night ? "Новая работа" : "Новое дело"}</h2>
        <label className="field">
          <input value={text} onChange={(e) => setText(e.target.value)} autoComplete="off" autoFocus
            placeholder="Например, полить цветы" aria-label="Что сделать" />
        </label>
        {error && <p className="line-error" role="alert">{error}</p>}
        <button type="submit" className="btn go wide-btn" disabled={busy}>Добавить</button>
      </form>
      <div className="kinds on-sky">
        <span>Записать другое:</span>
        {kinds.map((k) => <button key={k.key} type="button" className="chip" onClick={() => onKind(k.key)}>{k.label}</button>)}
      </div>
    </>
  );
}
