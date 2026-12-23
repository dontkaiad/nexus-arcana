import './newdesign.css'
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "./hooks/useApi";
import PeopleTab from "./people/PeopleTab.jsx";
import { Brain, Calendar, Check, Coins, List as ListIcon, Sparkles as LucideSparkles, Sun, Users } from "lucide-react";
import { BookOpen, Flame, Moon, Sparkles } from "./ui/icons.jsx";
import { B, fs, getOrb, getSky, lerp } from "./theme.js";
import { useOfflineQueue } from "./hooks/useOfflineQueue.js";
import { FAB, Sheet } from "./ui/primitives.jsx";
import { ArcanaLogo, NexusLogo } from "./ui/logos.jsx";
import { Stars, WeatherFx } from "./ui/effects.jsx";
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
  const [prog, setProg] = useState(() => (typeof window !== "undefined" && window.location.pathname === "/arcana") ? 1 : 0);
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
  const aRef = useRef(null);
  const offline = useOfflineQueue();

  const go = (toN) => {
    if (aRef.current) cancelAnimationFrame(aRef.current);
    // URL обновляется немедленно — без перезагрузки, анимация продолжается
    history.pushState(null, "", toN ? "/arcana" : "/nexus");
    // #37: при переключении ботов всегда сбрасываем оба бота на первый таб
    // («День» — Мой день / Сегодня), а не показываем последнее открытое.
    setNxP("day");
    setArP("day");
    const from = prog,
      to = toN ? 1 : 0,
      st = performance.now();
    const an = (now) => {
      const t = Math.min((now - st) / 1200, 1);
      const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      setProg(lerp(from, to, e));
      if (t < 1) aRef.current = requestAnimationFrame(an);
      else setIsN(toN);
    };
    setIsN(toN);
    aRef.current = requestAnimationFrame(an);
  };

  // Синхронизировать вид при навигации «Назад» (без анимации — поведение браузера)
  useEffect(() => {
    const onPop = () => {
      if (aRef.current) cancelAnimationFrame(aRef.current);
      const toArcana = window.location.pathname === "/arcana";
      setIsN(toArcana);
      setProg(toArcana ? 1 : 0);
      setNxP("day");
      setArP("day");
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const sky = useMemo(() => getSky(prog), [prog]);
  // wave7.4: погодный тинт фона для Nexus
  const weatherApi = useApi('/api/weather');
  const weatherKind = weatherApi.data?.kind || 'clear';
  const sun = getOrb(prog, true);
  const moon = getOrb(prog, false);
  const stOp = prog > 0.5 ? (prog - 0.5) * 2 : 0;
  const suOp = prog < 0.7 ? 1 : Math.max(0, 1 - (prog - 0.7) / 0.3);
  const moOp = prog > 0.3 ? Math.min(1, (prog - 0.3) / 0.3) : 0;
  const isDay = prog < 0.5;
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
    <div
      className={isDay ? "day" : "night"}
      style={{
        position: "relative",
        width: "100%",
        minHeight: "100vh",
        overflow: "hidden",
        background: `linear-gradient(180deg, ${sky.deep} 0%, ${sky.mid} 25%, ${sky.warm} 55%, ${sky.glow} 75%, ${sky.base} 100%)`,
        fontFamily: B,
      }}
    >
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Newsreader:ital,wght@0,400;0,500;0,600;1,400;1,500&family=Manrope:wght@400;500;600;700&family=JetBrains+Mono:wght@500;600&family=Caveat:wght@400;500&display=swap');
        @keyframes tw { 0% { opacity: 0.15 } 100% { opacity: 0.7 } }
        @keyframes nx-orbit { to { transform: rotate(360deg) } }
        @keyframes nx-pulse { 0%,100% { transform: scale(1); opacity: 0.55 } 50% { transform: scale(1.22); opacity: 0.95 } }
        @keyframes nx-glow { 0%,100% { opacity: 0.5; transform: scale(1) } 50% { opacity: 1; transform: scale(1.08) } }
        @keyframes nx-dot { 0%,80%,100% { opacity: 0.25; transform: translateY(0) } 40% { opacity: 1; transform: translateY(-2px) } }
        @keyframes nx-shimmer { 0% { background-position: -200% 0 } 100% { background-position: 200% 0 } }
        @keyframes nx-rain { 0% { transform: translateY(0); opacity: 0 } 10% { opacity: 1 } 100% { transform: translateY(105vh); opacity: 0.6 } }
        @keyframes nx-snow { 0% { transform: translateY(0); opacity: 0 } 10% { opacity: 1 } 100% { transform: translateY(105vh); opacity: 0.85 } }
        @keyframes nx-sway { 0% { margin-left: -8px } 100% { margin-left: 8px } }
        @keyframes nx-fog { 0% { transform: translateX(0) } 100% { transform: translateX(40%) } }
        @keyframes nx-cloud { 0% { transform: translateX(0) } 100% { transform: translateX(160vw) } }
        @keyframes nx-shine { 0% { opacity: 0.6 } 100% { opacity: 1 } }
        @property --nx-mcard-angle { syntax: '<angle>'; inherits: false; initial-value: 0deg; }
        @keyframes nx-mcard-holo { from { --nx-mcard-angle: 0deg } to { --nx-mcard-angle: 360deg } }
        @keyframes nx-mcard-in {
          0%   { transform: scale(0.96) rotateX(8deg); opacity: 0; filter: blur(4px) }
          60%  { transform: scale(1.01) rotateX(-2deg); opacity: 1; filter: blur(0) }
          100% { transform: scale(1) rotateX(0); opacity: 1 }
        }
        @keyframes nx-mcard-pulse { 0%,100% { opacity: 0.6; transform: scale(1) } 50% { opacity: 1; transform: scale(1.4) } }
        @keyframes nx-holo-border { 0% { background-position: 0% 50% } 100% { background-position: 300% 50% } }
        @keyframes nx-holo-shine {
          0%   { transform: translateX(-120%) skewX(-14deg); opacity: 0 }
          20%  { opacity: 0.9 }
          60%  { opacity: 0.9 }
          100% { transform: translateX(220%) skewX(-14deg); opacity: 0 }
        }
        * { box-sizing: border-box; margin: 0; padding: 0 }
        body { overflow-x: hidden }
        input::placeholder { color: ${sky.tM}; opacity: 0.75 }
      `}</style>

      {/* wave7.4 + wave8.9: погодный overlay — видно разницу clear/cloudy/rain/snow/fog */}
      {isDay && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            pointerEvents: "none",
            zIndex: 1,
            opacity: 0.65,
            transition: "background 1s ease",
            background:
              weatherKind === "rain"
                ? "linear-gradient(180deg, rgba(60,85,105,0.75) 0%, rgba(100,125,145,0.45) 100%)"
                : weatherKind === "snow"
                ? "linear-gradient(180deg, rgba(220,228,240,0.65) 0%, rgba(255,255,255,0.35) 100%)"
                : weatherKind === "fog"
                ? "linear-gradient(180deg, rgba(170,175,175,0.7) 0%, rgba(200,200,200,0.4) 100%)"
                : weatherKind === "cloudy"
                ? "linear-gradient(180deg, rgba(140,160,170,0.55) 0%, rgba(160,170,180,0.3) 100%)"
                : "linear-gradient(180deg, rgba(255,230,150,0.25) 0%, rgba(255,210,120,0.1) 100%)",
          }}
        />
      )}

      {isDay && <WeatherFx kind={weatherKind} isDay={isDay} />}

      <Stars op={stOp} />

      <div
        style={{
          position: "absolute",
          left: `${sun.x}%`,
          top: `${sun.y}%`,
          width: 70,
          height: 70,
          borderRadius: "50%",
          transform: "translate(-50%,-50%)",
          background:
            "radial-gradient(circle, rgba(255,240,200,0.85) 0%, rgba(255,200,100,0.35) 40%, transparent 70%)",
          opacity: suOp,
          pointerEvents: "none",
        }}
      />
      <div
        style={{
          position: "absolute",
          left: `${moon.x}%`,
          top: `${moon.y}%`,
          width: 50,
          height: 50,
          borderRadius: "50%",
          transform: "translate(-50%,-50%)",
          background:
            "radial-gradient(circle, rgba(220,230,255,0.8) 0%, rgba(180,200,240,0.25) 50%, transparent 70%)",
          opacity: moOp,
          pointerEvents: "none",
        }}
      />

      {/* HEADER с аватаркой */}
      <div
        style={{
          padding: "14px 16px 6px",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          position: "relative",
          zIndex: 2,
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 10,
          }}
        >
          {isDay ? <NexusLogo /> : <ArcanaLogo />}
          {(offline.queued > 0 || !offline.online) && (
            <div
              onClick={() => offline.flushNow()}
              title={offline.online ? "Отправить отложенные записи" : "Нет сети — записи в очереди"}
              style={{
                display: "inline-flex", alignItems: "center", gap: 4,
                padding: "3px 8px", borderRadius: 999, cursor: "pointer",
                fontSize: fs(10), fontWeight: 600, letterSpacing: "0.2px",
                background: offline.online ? `${sky.amber}22` : `${sky.red}22`,
                color: offline.online ? sky.amber : sky.red,
                border: `0.5px solid ${offline.online ? sky.amber : sky.red}55`,
                whiteSpace: "nowrap",
              }}
            >
              📴 {offline.queued > 0 ? offline.queued : ""}{offline.online && offline.queued > 0 ? " ↑" : ""}
            </div>
          )}
        </div>
        <div
          className="mode-toggle"
          onClick={() => go(!isN)}
          style={{
            cursor: "pointer",
            fontSize: fs(11),
            color: sky.tS,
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

      {/* BODY */}
      <div style={{ padding: "6px 14px 120px", position: "relative", zIndex: 2 }}>
        {Scr && <Scr {...shared} />}
      </div>

      {/* FAB — wave7.5.5: скрываем когда открыт любой модал */}
      {!fabOpen && !fabForm && !modal && (
        <FAB s={sky} onClick={() => setFabOpen(true)} />
      )}

      {/* BOTTOM NAV */}
      <div
        style={{
          position: "fixed",
          bottom: 0,
          left: 0,
          right: 0,
          zIndex: 10,
          padding: "10px 10px 18px",
          display: "flex",
          justifyContent: "center",
          gap: 2,
          background: isDay
            ? "linear-gradient(to top, rgba(240,231,216,0.85) 0%, rgba(240,231,216,0.55) 60%, rgba(240,231,216,0) 100%)"
            : "linear-gradient(to top, rgba(14,18,34,0.85) 0%, rgba(14,18,34,0.55) 60%, rgba(14,18,34,0) 100%)",
          backdropFilter: "blur(12px)",
          WebkitBackdropFilter: "blur(12px)",
        }}
      >
        {tabs.map((t) => {
          const active = page === t.k;
          const Ic = t.I;
          const iconInactiveColor = isDay ? sky.text : sky.tS;
          return (
            <div
              key={t.k}
              onClick={() => setPage(t.k)}
              style={{
                flex: 1,
                maxWidth: 84,
                textAlign: "center",
                padding: "8px 2px",
                borderRadius: 12,
                cursor: "pointer",
                background: active ? `${sky.acc}25` : "transparent",
                color: active ? sky.acc : sky.tS,
                transition: "all 0.2s",
              }}
            >
              <div style={{ display: "flex", justifyContent: "center" }}>
                <Ic
                  size={fs(19)}
                  color={active ? sky.acc : iconInactiveColor}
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
        <div className={isDay ? "day" : "night"} style={{ fontFamily: B }}>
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
