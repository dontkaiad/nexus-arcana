import './newdesign.css'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "./hooks/useApi";
import PeopleTab from "./people/PeopleTab.jsx";
import { Brain, Calendar, Check, Coins, List as ListIcon, Sparkles as LucideSparkles, Sun, Users } from "lucide-react";
import { BookOpen, Flame, Moon, Sparkles } from "./ui/icons.jsx";
import { B, fs } from "./theme.js";
import { Sky } from "./sky/Sky.jsx";
import { dayPhase, nightPhase, ownerNow } from "./sky/timeOfDay.js";
import { onOwnerOffset, ownerOffset } from "./sky/ownerClock.js";
import { applyTokens, palette, theme } from "./tokens.js";
import { useOfflineQueue } from "./hooks/useOfflineQueue.js";
import { FAB, Sheet } from "./ui/primitives.jsx";
import { ArcanaLogo, NexusLogo } from "./ui/logos.jsx";
import { NxDay } from "./nexus/Day.jsx";
import { NxTasks } from "./nexus/Tasks.jsx";
import { TaskSheet } from "./nexus/TaskSheet.jsx";
import { NxFinance } from "./nexus/Finance.jsx";
import { NxLists } from "./nexus/Lists.jsx";
import { NxMemory } from "./nexus/Memory.jsx";
import { NxCal } from "./nexus/Calendar.jsx";
import { ArDay } from "./arcana/Day.jsx";
import { ArSessions } from "./arcana/Sessions.jsx";
import { ArClients } from "./arcana/Clients.jsx";
import { ArRituals } from "./arcana/Rituals.jsx";
import { ArGrimoire } from "./arcana/Grimoire.jsx";
import { GrimoireDetail } from "./arcana/GrimoireDetail.jsx";
import { ArWork } from "./arcana/Work.jsx";
import { WorkSheet } from "./arcana/WorkSheet.jsx";
import { SessionDetail } from "./arcana/SessionDetail.jsx";
import { RitualDetail } from "./arcana/RitualDetail.jsx";
import { ClientDetail } from "./arcana/ClientDetail.jsx";
import { ARCANA_ADD, NEXUS_ADD, QuickAdd } from "./sheets/QuickAdd.jsx";
import { AdhdSheet, MoonPhasesSheet, StreaksSheet } from "./sheets/Profile.jsx";
import { FAB_TITLE, QuickForm } from "./sheets/QuickForm.jsx";

// ═══════════════════════════════════════════════════════════════
// APP
// ═══════════════════════════════════════════════════════════════

const nxTabs = [
  { k: "day", I: Sun, l: "День" },
  { k: "tasks", I: Check, l: "Задачи" },
  { k: "fin", I: Coins, l: "Финансы" },
  { k: "lists", I: ListIcon, l: "Списки" },
  { k: "mem", I: Brain, l: "Память" },
  { k: "cal", I: Calendar, l: "Календарь" },
];

const arTabs = [
  { k: "day", I: Moon, l: "День" },
  { k: "work", I: Sparkles, l: "Работы" },
  { k: "cli", I: Users, l: "Клиенты" },
  { k: "sess", I: LucideSparkles, l: "Расклады" },
  { k: "rit", I: Flame, l: "Ритуалы" },
  { k: "grim", I: BookOpen, l: "Гримуар" },
];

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
    const next = encodeURIComponent(window.location.origin + window.location.pathname);
    window.location.replace("https://login.heylark.dev/?next=" + next);
  }, [hasInitData, alreadyTriedLogin]);

  if (!hasInitData && !alreadyTriedLogin) {
    return null; // редирект на login.heylark.dev уже запущен
  }

  return <AppShell />;
}

function AppShell() {
  // Начальный вид без анимации: /arcana → Night, всё остальное → Day.
  // Lazy-initializer гарантирует однократное чтение pathname до первого рендера.
  const [isN, setIsN] = useState(() => typeof window !== "undefined" && window.location.pathname === "/arcana");
  const [nxP, setNxP] = useState("day");
  const [arP, setArP] = useState("day");
  const [modal, setModal] = useState(null);
  // Сигнал «задача закрыта из шита» → списки проигрывают exit-анимацию + refetch.
  const [taskClosedSig, setTaskClosedSig] = useState(null);
  // wave: статус сессии расклада вычисляется на бэке из вердиктов триплетов
  // (не хранится отдельным полем) — список ArSessions не узнаёт о вердиктах,
  // проставленных внутри открытого шита. Бампаем при закрытии шита сессии,
  // чтобы список перезапросил актуальный статус.
  const [sessChangedSig, setSessChangedSig] = useState(0);
  // PR-8: «Открыть в Людях» из досье / «Клиент Арканы» из карточки человека (в любом режиме)
  const [peopleReq, setPeopleReq] = useState(null);
  const [fabOpen, setFabOpen] = useState(false);
  const [fabForm, setFabForm] = useState(null);
  // the sky lives outside React (sky/engine.js); these are its handles
  const skyRef = useRef(null);
  const contentRef = useRef(null);
  const headerRef = useRef(null);
  const offline = useOfflineQueue();

  const go = (toN) => {
    // URL обновляется немедленно — без перезагрузки, анимация продолжается
    history.pushState(null, "", toN ? "/arcana" : "/nexus");
    skyRef.current?.goTo(toN);
  };

  // the transition passed its middle: the screens change under the sunk cards
  const onNight = useCallback((toN) => {
    const path = toN ? "/arcana" : "/nexus";
    if (window.location.pathname !== path) history.pushState(null, "", path);
    setIsN(toN);
    // #37: при переключении ботов всегда сбрасываем оба бота на первый таб
    // («День» — Мой день / Сегодня), а не показываем последнее открытое.
    setNxP("day");
    setArP("day");
  }, []);

  // Синхронизировать вид при навигации «Назад» (без анимации — поведение браузера)
  useEffect(() => {
    const onPop = () => {
      const toArcana = window.location.pathname === "/arcana";
      skyRef.current?.jump(toArcana);
      setIsN(toArcana);
      setNxP("day");
      setArP("day");
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // the owner's hour: rechecked each minute and when a screen brings her offset
  const [hour, setHour] = useState(() => ownerNow(ownerOffset()).hour);
  useEffect(() => {
    const tick = () => setHour(ownerNow(ownerOffset()).hour);
    const timer = setInterval(tick, 60000);
    const off = onOwnerOffset(tick);
    return () => { clearInterval(timer); off(); };
  }, []);

  const weatherApi = useApi('/api/weather');
  const weatherKind = weatherApi.data?.kind || 'clear';
  const dp = dayPhase(hour);
  const np = nightPhase(hour);
  const scene = useMemo(() => ({ dayPhase: dp, nightPhase: np, weather: weatherKind }), [dp, np, weatherKind]);
  const sky = useMemo(() => theme(palette(isN, dp, np)), [isN, dp, np]);
  useLayoutEffect(() => {
    // both sets (--nx-*, --ar-*); the one on screen goes last and owns the shared tokens
    applyTokens(!isN, palette(!isN, dp, np));
    applyTokens(isN, palette(isN, dp, np));
  }, [isN, dp, np]);

  const isDay = !isN;
  const tabs = isDay ? nxTabs : arTabs;
  const page = isDay ? nxP : arP;
  const setPage = isDay ? setNxP : setArP;

  const openTask = (t) => setModal({ type: "task", payload: t });
  const openAdhd = () => setModal({ type: "adhd" });
  const openClient = (c) => setModal({ type: "client", payload: c });
  const openSession = (x) => setModal({ type: "session", payload: x });
  const openRitual = (r) => setModal({ type: "ritual", payload: r });
  const openGrimoire = (g) => setModal({ type: "grimoire", payload: g });
  const openWork = (w) => setModal({ type: "work", payload: w });
  // wave6.3: модалки для streaks + moon phases
  const openStreaks = () => setModal({ type: "streaks" });
  const openMoonPhases = () => setModal({ type: "moon-phases" });

  // wave9: внешний триггер фильтра для Расклады (тап «Сбылось в практике» → wait)
  const [sessFilterRequest, setSessFilterRequest] = useState(null);
  const consumeSessFilter = () => {
    const v = sessFilterRequest;
    if (v) setSessFilterRequest(null);
    return v;
  };

  // из карточки человека → досье клиента в Аркане (переключаем на ночь, если сейчас день)
  const openClientFromPeople = (cid) => {
    if (isDay) go(true);
    setModal({ type: "client", payload: { id: String(cid) } });
  };
  const openPersonFromClient = (pid) => {
    setModal(null);
    setPeopleReq({ id: pid });
  };

  const shared = {
    s: sky, openClientFromPeople, openTask, openAdhd, openClient, openSession, openRitual, openGrimoire, openWork,
    openStreaks, openMoonPhases,
    taskClosedSig,
    sessChangedSig,
    sessFilterRequest, consumeSessFilter,
    // wave6.3: навигация по табам из виджетов
    navigate: (tab, opts) => {
      if (tab === "sess" && opts?.filter) setSessFilterRequest(opts.filter);
      setPage(tab);
    },
  };
  const nxS = { day: NxDay, tasks: NxTasks, fin: NxFinance, lists: NxLists, mem: NxMemory, cal: NxCal };
  const arS = { day: ArDay, work: ArWork, sess: ArSessions, cli: ArClients, rit: ArRituals, grim: ArGrimoire };
  const Scr = (isDay ? nxS : arS)[page];

  return (
    <div className={`app-shell-root ${isDay ? "day" : "night"}`} style={{ fontFamily: B }}>
      <Sky night={isN} scene={scene} engineRef={skyRef} contentRef={contentRef} headerRef={headerRef} onNight={onNight} />

      <div className="app-shell">
      {/* HEADER с аватаркой */}
      <header ref={headerRef} className="app-header">
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 10,
          }}
        >
          {isDay ? <NexusLogo color="#fff" /> : <ArcanaLogo />}
          {(offline.queued > 0 || !offline.online) && (
            <div
              onClick={() => offline.flushNow()}
              title={offline.online ? "Отправить отложенные записи" : "Нет сети — записи в очереди"}
              style={{
                display: "inline-flex", alignItems: "center", gap: 4,
                padding: "3px 8px", borderRadius: 999, cursor: "pointer",
                fontSize: fs(10), fontWeight: 600, letterSpacing: "0.2px",
                background: sky.base,
                color: offline.online ? sky.amber : sky.red,
                border: `0.5px solid ${offline.online ? sky.amber : sky.red}55`,
                whiteSpace: "nowrap",
              }}
            >
              📴 {offline.queued > 0 ? offline.queued : ""}{offline.online && offline.queued > 0 ? " ↑" : ""}
            </div>
          )}
        <div
          className="mode-toggle"
          onClick={() => go(!isN)}
          style={{
            cursor: "pointer",
            fontSize: fs(11),
            userSelect: "none",
            display: "flex",
            alignItems: "center",
            gap: 6,
          }}
        >
          {isDay ? (
            <>
              <Moon size={fs(13)} color={sky.tS} /> →
            </>
          ) : (
            <>
              ← <Sun size={fs(13)} color={sky.tS} />
            </>
          )}
        </div>
        </div>
      </header>

      {/* BODY */}
      <main ref={contentRef} className="app-content">
        {Scr && <Scr {...shared} />}
      </main>

      {/* FAB — wave7.5.5: скрываем когда открыт любой модал */}
      {!fabOpen && !fabForm && !modal && (
        <FAB s={sky} onClick={() => setFabOpen(true)} />
      )}

      {/* BOTTOM NAV */}
      <nav className="app-nav glass" aria-label="Разделы">
        {tabs.map((t) => {
          const active = page === t.k;
          const Ic = t.I;
          return (
            <div
              key={t.k}
              onClick={() => setPage(t.k)}
              style={{
                flex: "1 1 auto",
                textAlign: "center",
                padding: "7px 0",
                borderRadius: 18,
                cursor: "pointer",
                background: active ? sky.acc : "transparent",
                color: active ? sky.on : sky.tS,
                transition: "all 0.2s",
              }}
            >
              <div style={{ display: "flex", justifyContent: "center" }}>
                <Ic
                  size={fs(19)}
                  color={active ? sky.on : sky.tS}
                  strokeWidth={active ? 2.2 : 1.6}
                />
              </div>
              <div
                style={{
                  fontSize: fs(10),
                  marginTop: 3,
                  fontWeight: active ? 500 : 400,
                }}
              >
                {t.l}
              </div>
            </div>
          );
        })}
      </nav>
      </div>

      {/* МОДАЛКИ */}
      <Sheet s={sky} open={modal?.type === "task"} onClose={() => setModal(null)} title={modal?.payload?.title || "Задача"}>
        {modal?.payload && (
          <TaskSheet
            s={sky}
            task={modal.payload}
            onClose={() => setModal(null)}
            onClosed={(id) => setTaskClosedSig({ id, ts: Date.now() })}
          />
        )}
      </Sheet>

      <Sheet s={sky} open={modal?.type === "adhd"} onClose={() => setModal(null)} title="🦋 СДВГ-профиль">
        <AdhdSheet s={sky} open={modal?.type === "adhd"} />
      </Sheet>

      <Sheet s={sky} open={modal?.type === "streaks"} onClose={() => setModal(null)} title="🔥 Стрики">
        <StreaksSheet s={sky} open={modal?.type === "streaks"} />
      </Sheet>

      <Sheet s={sky} open={modal?.type === "moon-phases"} onClose={() => setModal(null)} title="Фазы луны">
        <MoonPhasesSheet s={sky} open={modal?.type === "moon-phases"} />
      </Sheet>

      <Sheet
        s={sky}
        open={modal?.type === "client"}
        onClose={() => setModal(null)}
        title="Клиент"
      >
        {modal?.payload?.id && <ClientDetail s={sky} id={modal.payload.id} onOpenPerson={openPersonFromClient} />}
      </Sheet>

      {peopleReq && createPortal(
        <div className={`sky-window ${isDay ? "day" : "night"}`} style={{ fontFamily: B }}>
          <PeopleTab s={sky} Sheet={Sheet} initialId={peopleReq.id} onClose={() => setPeopleReq(null)}
            onOpenClient={(cid) => { setPeopleReq(null); openClientFromPeople(cid); }} />
        </div>, document.body)}

      <Sheet
        s={sky}
        open={modal?.type === "session"}
        onClose={() => { setModal(null); setSessChangedSig((x) => x + 1); }}
        title="Расклад"
      >
        {(modal?.payload?.slug || modal?.payload?.id) && (
          <SessionDetail
            s={sky}
            id={modal.payload.id}
            slug={modal.payload.slug || modal.payload.id}
          />
        )}
      </Sheet>

      <Sheet
        s={sky}
        open={modal?.type === "ritual"}
        onClose={() => setModal(null)}
        title="Ритуал"
      >
        {modal?.payload?.id && <RitualDetail s={sky} id={modal.payload.id} />}
      </Sheet>

      <Sheet
        s={sky}
        open={modal?.type === "grimoire"}
        onClose={() => setModal(null)}
        title="Гримуар"
      >
        {modal?.payload?.id && <GrimoireDetail s={sky} id={modal.payload.id} />}
      </Sheet>

      <Sheet
        s={sky}
        open={modal?.type === "work"}
        onClose={() => setModal(null)}
        title="Работа"
      >
        {modal?.payload?.payload && (
          <WorkSheet s={sky} work={modal.payload.payload} onClose={() => setModal(null)} />
        )}
      </Sheet>

      <Sheet s={sky} open={fabOpen && !fabForm} onClose={() => setFabOpen(false)} title="Добавить">
        <QuickAdd
          s={sky}
          actions={isDay ? NEXUS_ADD : ARCANA_ADD}
          onPick={(k) => setFabForm(k)}
        />
      </Sheet>

      <Sheet
        s={sky}
        open={!!fabForm}
        onClose={() => { setFabForm(null); setFabOpen(false); }}
        title={FAB_TITLE[fabForm] || ""}
      >
        {fabForm && (
          <QuickForm
            s={sky}
            kind={fabForm}
            botType={isDay ? "nexus" : "arcana"}
            onDone={() => { setFabForm(null); setFabOpen(false); }}
          />
        )}
      </Sheet>
    </div>
  );
}
