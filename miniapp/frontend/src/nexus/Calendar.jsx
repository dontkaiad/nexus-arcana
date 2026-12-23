// Nexus: calendar tab.
import { useMemo, useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptCalendar } from "../adapters";
import { apiPost } from "../api";
import { H, T, fs } from "../theme.js";
import { plural } from "../helpers.js";
import { Chk, ErrorBox, Glass, Pill, SectionLabel } from "../ui/primitives.jsx";

// ═══════════════════════════════════════════════════════════════
// NEXUS — CALENDAR (default=month)
// ═══════════════════════════════════════════════════════════════

const RU_MONTHS_FULL = [
  "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
  "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
];

const RU_MONTHS_GEN = [
  "января", "февраля", "марта", "апреля", "мая", "июня",
  "июля", "августа", "сентября", "октября", "ноября", "декабря",
];

function CalendarHolidaysSummary({ s, holidayDays, shortDays, workingWeekends, holidaysInfo, monthGen }) {
  const [open, setOpen] = useState(false);
  const namedHolidays = (holidaysInfo || []).filter((h) => h.kind !== "short");
  const shortInfo = (holidaysInfo || []).filter((h) => h.kind === "short");
  return (
    <Glass s={s} style={{ padding: "10px 14px", marginBottom: 0, cursor: namedHolidays.length > 0 ? "pointer" : "default" }}
           onClick={() => namedHolidays.length > 0 && setOpen((v) => !v)}>
      <div style={{ fontSize: fs(12), color: s.tS, lineHeight: 1.5 }}>
        {holidayDays.length > 0 && (
          <div>
            🏖 В этом месяце {holidayDays.length}{" "}
            {plural(holidayDays.length, "нерабочий день", "нерабочих дня", "нерабочих дней")}:{" "}
            <span style={{ color: "#b07a2e", fontWeight: 500 }}>
              {holidayDays.join(", ")} {monthGen}
            </span>
          </div>
        )}
        {shortDays.length > 0 && (
          <div>
            ⏰ {plural(shortDays.length, "Сокращённый", "Сокращённых", "Сокращённых")}{" "}
            {shortDays.length > 1 ? plural(shortDays.length, "день", "дня", "дней") : "день"}:{" "}
            <span style={{ color: "#c08438", fontWeight: 500 }}>
              {shortDays.join(", ")} {monthGen}
            </span>
          </div>
        )}
        {workingWeekends.length > 0 && (
          <div>
            ⚙ {plural(workingWeekends.length, "Рабочий выходной", "Рабочих выходных", "Рабочих выходных")}:{" "}
            <span style={{ fontWeight: 500 }}>
              {workingWeekends.join(", ")} {monthGen}
            </span>
          </div>
        )}
      </div>
      {open && namedHolidays.length > 0 && (
        <div style={{ marginTop: 8, paddingTop: 8, borderTop: `1px solid ${s.brd}`,
                      fontSize: fs(11), color: s.text, lineHeight: 1.6 }}>
          {namedHolidays.map((h) => (
            <div key={`${h.day}-${h.kind}`}>
              <span style={{ color: "#b07a2e", fontWeight: 500, minWidth: 28, display: "inline-block" }}>
                {h.day}
              </span>{" "}
              {h.name}
            </div>
          ))}
          {shortInfo.length > 0 && shortInfo.map((h) => (
            <div key={`${h.day}-short`}>
              <span style={{ color: "#c08438", fontWeight: 500, minWidth: 28, display: "inline-block" }}>
                {h.day}
              </span>{" "}
              {h.name}
            </div>
          ))}
        </div>
      )}
    </Glass>
  );
}

export function NxCal({ s }) {
  const now = new Date();
  const [view, setView] = useState("month");
  const [monthStr, setMonthStr] = useState(
    `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`
  );
  const [picked, setPicked] = useState(now.getDate());
  const [weekStart, setWeekStart] = useState(() => {
    const d = new Date();
    const dow = (d.getDay() + 6) % 7;  // Пн=0
    d.setDate(d.getDate() - dow);
    d.setHours(0, 0, 0, 0);
    return d;
  });
  const [doneIds, setDoneIds] = useState({});
  const daysShort = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

  const { data, loading, error, refetch } = useApi(`/api/calendar?month=${monthStr}`, [monthStr]);
  const cal = loading || error
    ? { tasksByDay: {}, overdueByDay: {}, holidayDays: [], shortDays: [], workingWeekends: [], holidaysInfo: [] }
    : adaptCalendar(data);
  const { tasksByDay, overdueByDay, holidayDays, shortDays, workingWeekends, holidaysInfo } = cal;
  const holidaySet = useMemo(() => new Set(holidayDays || []), [holidayDays]);
  const workingWeekendSet = useMemo(() => new Set(workingWeekends || []), [workingWeekends]);
  const holidayNameByDay = useMemo(() => {
    const m = {};
    for (const h of holidaysInfo || []) {
      if (h.kind !== "short" && !m[h.day]) m[h.day] = h.name;
    }
    return m;
  }, [holidaysInfo]);

  const toggleCalTask = async (id) => {
    if (!id || doneIds[id]) return;
    setDoneIds((p) => ({ ...p, [id]: true }));
    try {
      await apiPost(`/api/tasks/${id}/done`);
      refetch();
    } catch (_) {
      setDoneIds((p) => ({ ...p, [id]: false }));
    }
  };

  const year = parseInt(monthStr.slice(0, 4), 10);
  const month0 = parseInt(monthStr.slice(5, 7), 10) - 1;
  const title = `${RU_MONTHS_FULL[month0]} ${year}`;

  const firstDate = new Date(year, month0, 1);
  // Пн=1 ... Вс=7 (в JS Вс=0). Позиция первого числа (0..6 для Пн..Вс)
  const jsDow = firstDate.getDay();
  const monthStart = (jsDow + 6) % 7; // 0=Пн
  const daysInMonth = new Date(year, month0 + 1, 0).getDate();
  const todayKey = now.getDate();
  const todayMonthMatch =
    now.getFullYear() === year && now.getMonth() === month0;

  const weeks = [];
  let cur = [];
  for (let i = 0; i < monthStart; i++) cur.push(null);
  for (let d = 1; d <= daysInMonth; d++) {
    cur.push(d);
    if (cur.length === 7) {
      weeks.push(cur);
      cur = [];
    }
  }
  if (cur.length) {
    while (cur.length < 7) cur.push(null);
    weeks.push(cur);
  }

  // Дни предыдущего месяца — для filler в первой неделе.
  const prevMonthDaysCount = new Date(year, month0, 0).getDate();
  // Заменяем null'ы в weeks на «out-of-month» дни (с прошлого/следующего месяца).
  const filledWeeks = weeks.map((w, wi) => w.map((d, di) => {
    if (d) return { d, inMonth: true };
    if (wi === 0) {
      // первая неделя — числа предыдущего месяца
      const offset = monthStart - di; // monthStart - di = сколько дней назад от 1-го
      return { d: prevMonthDaysCount - offset + 1, inMonth: false };
    }
    // последняя неделя — следующего месяца, нумерация продолжается
    const flat = wi * 7 + di;
    const dayInNext = flat - (monthStart + daysInMonth) + 1;
    return { d: dayInNext, inMonth: false };
  }));

  const goPrev = () => {
    const d = new Date(year, month0 - 1, 1);
    setMonthStr(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
    setPicked(1);
  };
  const goNext = () => {
    const d = new Date(year, month0 + 1, 1);
    setMonthStr(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
    setPicked(1);
  };
  const goToday = () => {
    const t = new Date();
    setMonthStr(`${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}`);
    setPicked(t.getDate());
  };

  const calHeader = (
    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
      <span
        onClick={goPrev}
        style={{ cursor: "pointer", padding: "2px 8px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
        aria-label="Предыдущий месяц"
      >‹</span>
      <span style={{ ...T.h2, flex: 1, textAlign: "center" }}>
        {title}
      </span>
      {!todayMonthMatch && (
        <Pill s={s} onClick={goToday}>Сегодня</Pill>
      )}
      <span
        onClick={goNext}
        style={{ cursor: "pointer", padding: "2px 8px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
        aria-label="Следующий месяц"
      >›</span>
    </div>
  );

  // #50: единый цветовой словарь ячейки — один сигнал на состояние.
  //   золото = сегодня · акцент = выбранный день / есть задачи ·
  //   красный = просрочка · золотая точка = нерабочий день (праздник/перенос).
  // Будни-выходные (рабочая суббота) и сокращённые дни разъяснены в блоке
  // «нерабочие дни» под сеткой — в самой сетке их не подсвечиваем.
  const GOLD = "#b07a2e";
  const renderDayCell = ({ d, inMonth }, di) => {
    const isToday = inMonth && todayMonthMatch && d === todayKey;
    const isPicked = inMonth && d === picked;
    const has = inMonth ? tasksByDay[d] : null;
    const count = Array.isArray(has) ? has.length : 0;
    const hasOverdue = inMonth && !!overdueByDay[d];
    const isWeekend = di === 5 || di === 6;
    const isHoliday = inMonth && holidaySet.has(d);
    const isWorkingWeekend = inMonth && workingWeekendSet.has(d);
    const isDayOff = (isWeekend || isHoliday) && !isWorkingWeekend;

    let numColor = s.text;
    if (isToday) numColor = GOLD;
    else if (isPicked) numColor = s.acc;
    else if (isDayOff) numColor = s.tM;

    const dots = [];
    if (isHoliday) dots.push(GOLD);
    if (count > 0) dots.push(s.acc);
    if (hasOverdue) dots.push(s.red);

    return (
      <div
        key={di}
        onClick={() => inMonth && setPicked(d)}
        style={{
          textAlign: "center",
          padding: "5px 2px",
          borderRadius: 10,
          background: isToday ? `${GOLD}14` : isPicked ? `${s.acc}1f` : "transparent",
          border: `1.5px solid ${isToday ? GOLD : isPicked ? s.acc : "transparent"}`,
          cursor: inMonth ? "pointer" : "default",
          minHeight: 44,
          opacity: !inMonth ? 0.4 : 1,
        }}
      >
        <div
          style={{
            fontSize: fs(13),
            fontWeight: isToday || isPicked ? 600 : 400,
            color: numColor,
            fontFamily: H,
          }}
        >
          {d}
        </div>
        <div style={{
          height: 8, marginTop: 3,
          display: "flex", justifyContent: "center", alignItems: "center", gap: 3,
        }}>
          {dots.map((c, i) => (
            <span key={i} style={{ width: 4, height: 4, borderRadius: 2, background: c }} />
          ))}
        </div>
      </div>
    );
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 10 }}>
        <div className="page-title">Календарь</div>
        <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
          <Pill s={s} active={view === "week"} onClick={() => setView("week")}>
            Неделя
          </Pill>
          <Pill s={s} active={view === "month"} onClick={() => setView("month")}>
            Месяц
          </Pill>
        </div>
      </div>
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {view === "month" && (
        <Glass s={s} style={{ padding: "14px 12px", marginBottom: 0 }}>
          {calHeader}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(7, 1fr)",
              gap: 3,
              marginBottom: 4,
            }}
          >
            {daysShort.map((d, i) => (
              <div
                key={d}
                style={{
                  textAlign: "center", fontSize: fs(10), color: s.tS, padding: 3,
                  opacity: i >= 5 ? 0.7 : 1,
                }}
              >
                {d}
              </div>
            ))}
          </div>
          {filledWeeks.map((w, wi) => (
            <div
              key={wi}
              style={{ display: "grid", gridTemplateColumns: "repeat(7, 1fr)", gap: 3, marginBottom: 3 }}
            >
              {w.map(renderDayCell)}
            </div>
          ))}
        </Glass>
      )}

      {view === "week" && (() => {
        const today = new Date();
        const todayKeyIso = today.toDateString();
        const todayMidnight = new Date(today.getFullYear(), today.getMonth(), today.getDate());
        const weekDays = [];
        for (let i = 0; i < 7; i++) {
          const d = new Date(weekStart);
          d.setDate(weekStart.getDate() + i);
          const dayNum = d.getDate();
          const isSameMonth = d.getFullYear() === year && d.getMonth() === month0;
          const isToday = d.toDateString() === todayKeyIso;
          weekDays.push({
            dayNum, isSameMonth, date: d,
            weekday: daysShort[i],
            tasks: isSameMonth ? (tasksByDay[dayNum] || []) : [],
            isToday,
            isPast: !isToday && d < todayMidnight,
            isHoliday: isSameMonth && holidaySet.has(dayNum),
            isWeekend: i === 5 || i === 6,
          });
        }
        const lastDay = weekDays[6].date;
        const fmt = (d) => `${d.getDate()} ${RU_MONTHS_GEN[d.getMonth()]}`;
        const headerTitle = weekStart.getMonth() === lastDay.getMonth()
          ? `${weekStart.getDate()}–${lastDay.getDate()} ${RU_MONTHS_GEN[lastDay.getMonth()]}`
          : `${fmt(weekStart)} – ${fmt(lastDay)}`;
        const goPrevWeek = () => {
          const d = new Date(weekStart);
          d.setDate(d.getDate() - 7);
          setWeekStart(d);
          // если новый weekStart в другом месяце — синкаем monthStr
          if (d.getMonth() !== month0 || d.getFullYear() !== year) {
            setMonthStr(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
          }
        };
        const goNextWeek = () => {
          const d = new Date(weekStart);
          d.setDate(d.getDate() + 7);
          setWeekStart(d);
          if (d.getMonth() !== month0 || d.getFullYear() !== year) {
            setMonthStr(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
          }
        };
        const goThisWeek = () => {
          const d = new Date();
          const dow = (d.getDay() + 6) % 7;
          d.setDate(d.getDate() - dow);
          d.setHours(0, 0, 0, 0);
          setWeekStart(d);
          setMonthStr(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
          setPicked(new Date().getDate());
        };
        const isThisWeek = (() => {
          const d = new Date();
          const dow = (d.getDay() + 6) % 7;
          d.setDate(d.getDate() - dow);
          d.setHours(0, 0, 0, 0);
          return d.getTime() === weekStart.getTime();
        })();
        return (
          // #51: убрали внешний <Glass> — карточки дней сами в стекле,
          // не нужен ещё один контейнер с фоном (стекло-в-стекле).
          <div style={{ padding: "0 2px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
              <span onClick={goPrevWeek}
                style={{ cursor: "pointer", padding: "2px 8px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
                aria-label="Предыдущая неделя">‹</span>
              <span style={{ ...T.h2, flex: 1, textAlign: "center" }}>{headerTitle}</span>
              {!isThisWeek && (<Pill s={s} onClick={goThisWeek}>Сегодня</Pill>)}
              <span onClick={goNextWeek}
                style={{ cursor: "pointer", padding: "2px 8px", color: s.tS, fontSize: fs(20), lineHeight: 1 }}
                aria-label="Следующая неделя">›</span>
            </div>
            <div>
              {weekDays.map((wd, i) => {
                const isPicked = wd.isSameMonth && wd.dayNum === picked && !wd.isToday;
                // #50: полупрозрачное стекло на тёплом дневном градиенте
                // топило текст. Карточки дней недели — на плотном фоне s.base,
                // текст всегда s.text. Сегодня выделяется тёплым кантом
                // (s.amber — основной дневной акцент) + чипом «СЕГОДНЯ»,
                // выбранный день — тем же кантом послабее.
                const cardOpacity = !wd.isSameMonth ? 0.45 : wd.isPast ? 0.62 : 1;
                return (
                  <div
                    key={i}
                    onClick={() => { if (wd.isSameMonth) setPicked(wd.dayNum); }}
                    style={{
                      padding: "12px 14px",
                      marginBottom: 8,
                      borderRadius: 14,
                      cursor: wd.isSameMonth ? "pointer" : "default",
                      opacity: cardOpacity,
                      background: s.base,
                      boxShadow: "0 1px 4px rgba(60,80,70,0.10)",
                      border: wd.isToday
                        ? `2px solid ${s.amber}`
                        : isPicked
                        ? `2px solid ${s.amber}77`
                        : `1px solid ${s.brd}`,
                    }}
                  >
                    <div style={{
                      display: "flex", justifyContent: "space-between", alignItems: "center",
                      fontSize: fs(12), color: s.text, fontWeight: wd.isToday ? 700 : 500,
                    }}>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                        {wd.isToday && (
                          <span style={{
                            fontSize: fs(9), fontWeight: 700, color: "#fff",
                            background: s.amber, padding: "2px 7px", borderRadius: 7,
                            letterSpacing: "0.4px",
                          }}>СЕГОДНЯ</span>
                        )}
                        <span>
                          {wd.weekday}, {wd.dayNum}
                          {wd.isHoliday && <span style={{ marginLeft: 5, color: GOLD }}>✦</span>}
                        </span>
                      </span>
                      <span style={{ color: s.tM, fontSize: fs(11), fontWeight: 500 }}>
                        {wd.tasks.length > 0 ? `${wd.tasks.length} шт.` : "свободно"}
                      </span>
                    </div>
                    {wd.tasks.length > 0 && (
                      <div style={{ marginTop: 6 }}>
                        {wd.tasks.slice(0, 3).map((t, j) => (
                          <div key={j} style={{ fontSize: fs(12), color: s.text, marginTop: 3 }}>
                            {t.time ? <b style={{ color: s.amber }}>{t.time}</b> : "• "}{t.time ? " " : ""}{t.title}
                          </div>
                        ))}
                        {wd.tasks.length > 3 && (
                          <div style={{ fontSize: fs(11), color: s.tM, marginTop: 3 }}>
                            и ещё {wd.tasks.length - 3}…
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        );
      })()}

      {/* Сводка нерабочих дней + сокращённых + рабочих выходных — только в Месяце */}
      {view === "month" && (holidayDays.length > 0 || shortDays.length > 0 || workingWeekends.length > 0) && (
        <CalendarHolidaysSummary
          s={s}
          holidayDays={holidayDays}
          shortDays={shortDays}
          workingWeekends={workingWeekends}
          holidaysInfo={holidaysInfo}
          monthGen={RU_MONTHS_GEN[month0]}
        />
      )}

      {/* Подробности выбранного дня — только в Месяце. #50: заголовок дня
          вынесен из карточки в SectionLabel над ней. #52: в табе Неделя
          блок задач произвольного дня под списком 7 дней не нужен. */}
      {view === "month" && (
      <>
      <SectionLabel
        s={s}
        meta={holidayNameByDay[picked]
          ? <span style={{ color: GOLD }}>{holidayNameByDay[picked]}</span>
          : undefined}
      >
        {picked} {RU_MONTHS_GEN[month0]}
      </SectionLabel>
      <Glass s={s} style={{ padding: "6px 14px 10px", marginBottom: 0 }}>
        {loading && <div style={{ fontSize: fs(13), color: s.tS, padding: "6px 0" }}>Загружаю…</div>}
        {!loading && !tasksByDay[picked] && (
          <div style={{ textAlign: "center", padding: "12px 4px 4px" }}>
            <div style={{ fontSize: fs(36), marginBottom: 6 }}>📅</div>
            <div style={{ fontSize: fs(13), color: s.tM }}>В этот день всё свободно</div>
          </div>
        )}
        {!loading && (tasksByDay[picked] || []).length > 0 && (
          <div style={{ display: "flex", flexDirection: "column" }}>
            {(tasksByDay[picked] || []).map((t, i) => {
              const done = !!doneIds[t.id];
              return (
                <div key={t.id || i} style={{
                  display: "flex", alignItems: "center", gap: 10,
                  padding: "10px 0",
                  borderTop: i === 0 ? "none" : `1px solid ${s.brd}`,
                  opacity: done ? 0.45 : 1,
                }}>
                  {/* #63: задачи без времени теперь занимают тот же слот
                      что и время — пишем «весь день», высота строки одинакова. */}
                  <span style={{
                    fontFamily: "'SF Mono', Menlo, monospace",
                    fontSize: t.time ? fs(14) : fs(11),
                    color: t.time ? s.acc : s.tS,
                    fontWeight: t.time ? 600 : 500,
                    minWidth: 44, textAlign: t.time ? "left" : "center",
                  }}>{t.time || "весь день"}</span>
                  <Chk s={s} done={done} onClick={() => toggleCalTask(t.id)} />
                  <div style={{
                    flex: 1, minWidth: 0,
                    fontSize: fs(14), color: s.text, fontWeight: 500,
                    textDecoration: done ? "line-through" : "none",
                    wordBreak: "break-word",
                  }}>
                    {t.title}
                    {t.rpt && <span style={{ marginLeft: 6, fontSize: fs(11), color: s.tS, fontWeight: 400 }}>{t.rpt}</span>}
                  </div>
                  {t.cat && (
                    <span style={{
                      display: "inline-flex", alignItems: "center",
                      padding: "3px 9px", borderRadius: 10,
                      fontSize: fs(13), background: `${s.acc}33`, color: s.text, fontWeight: 500,
                      flexShrink: 0, whiteSpace: "nowrap",
                    }}>
                      {String(t.cat).split(" ")[0]}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Glass>
      </>
      )}
    </div>
  );
}
