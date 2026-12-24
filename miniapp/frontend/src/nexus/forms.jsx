// Nexus: quick-add forms (expense, task, note, memory, list).
import { Icon } from '../shell/Brain.jsx'
import { useEffect, useState } from "react";
import { apiGet, apiPatch, apiPost } from "../api";
import { B, fs } from "../theme.js";
import { Pill, PillSelect } from "../ui/primitives.jsx";
import { Input, PRIOS, SubmitBtn } from "../ui/forms.jsx";
import { notify } from "../data/notice.js";
import { catName } from "../shell/logic.js";

const NEXUS_FINANCE_TYPES = [
  { k: "expense", label: "Расход" },
  { k: "income", label: "Доход" },
  { k: "debt", label: "Долг" },
];

const ARCANA_FINANCE_TYPES = [
  { k: "expense", label: "Расход" },
  { k: "practice_income", label: "Доход от практики" },
];

export function ExpenseForm({ s, onSubmit, busy, botType = "nexus" }) {
  const financeTypes = botType === "arcana" ? ARCANA_FINANCE_TYPES : NEXUS_FINANCE_TYPES;
  const [type, setType] = useState("expense");
  const [amount, setAmount] = useState("");
  const [cat, setCat] = useState("");
  const [desc, setDesc] = useState("");
  const [splits, setSplits] = useState([]); // [{cat, amount, desc}]
  // debt-only
  const [debtName, setDebtName] = useState("");
  const [debtDeadline, setDebtDeadline] = useState("");
  const [debtDir, setDebtDir] = useState("borrowed");  // #123: направление
  const [expenseCats, setExpenseCats] = useState([]);
  const [incomeCats, setIncomeCats] = useState([]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=expense");
        if (!cancelled && r?.categories) setExpenseCats(r.categories);
      } catch (_) { /* ignore */ }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=income");
        if (!cancelled && r?.categories) setIncomeCats(r.categories);
      } catch (_) { /* ignore */ }
    })();
    return () => { cancelled = true; };
  }, []);

  const catsForType = type === "income" ? incomeCats : expenseCats;

  const changeType = (t) => {
    setType(t);
    setSplits([]);
    if (t === "practice_income") {
      setCat("");
    } else if (t === "income") {
      setCat(incomeCats[0] || "");
    } else if (t === "debt") {
      setCat("");
    } else {
      setCat(expenseCats[0] || "");
    }
  };

  const addSplit = () => setSplits((x) => [...x, { cat: expenseCats[0] || "", amount: "", desc: "" }]);
  const updSplit = (i, patch) => setSplits((x) => x.map((s0, idx) => idx === i ? { ...s0, ...patch } : s0));
  const rmSplit = (i) => setSplits((x) => x.filter((_, idx) => idx !== i));

  const total = parseFloat(amount) || 0;
  const splitSum = splits.reduce((a, r) => a + (parseFloat(r.amount) || 0), 0);
  const remainder = total - splitSum;

  const needsCat = type === "expense";
  let valid = false;
  if (type === "debt") {
    valid = debtName.trim().length > 0 && total > 0;
  } else {
    valid = total > 0 && (!needsCat || !!cat);
    if (type === "expense" && splits.length > 0) {
      const allRowsOk = splits.every((r) => parseFloat(r.amount) > 0 && !!r.cat);
      valid = valid && allRowsOk && remainder > 0;
    }
  }

  const submitLabel = busy
    ? "Сохраняю..."
    : type === "expense"
      ? "Сохранить расход"
      : type === "debt"
        ? ((debtDir === "repaid" || debtDir === "received") ? "Записать платёж" : "Записать долг")
        : "Сохранить доход";

  const comingSoon = () => notify("Coming soon");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(11), color: s.tS }}>Тип</div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {financeTypes.map((t) => (
          <Pill key={t.k} s={s} active={type === t.k} onClick={() => changeType(t.k)}>
            {t.label}
          </Pill>
        ))}
      </div>

      {type === "debt" ? (
        (() => {
          const DIRS = [
            { k: "borrowed", label: "Заняла", who: "У кого заняла (имя)", dl: true },
            { k: "repaid", label: "Вернула долг", who: "Кому вернула (имя)", dl: false },
            { k: "lent", label: "Дала в долг", who: "Кому дала (имя)", dl: true },
            { k: "received", label: "Мне вернули", who: "Кто вернул (имя)", dl: false },
          ];
          const cur = DIRS.find((d) => d.k === debtDir) || DIRS[0];
          return (
            <>
              <div style={{ fontSize: fs(11), color: s.tS }}>Направление</div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {DIRS.map((d) => (
                  <Pill key={d.k} s={s} active={debtDir === d.k} onClick={() => setDebtDir(d.k)}>
                    {d.label}
                  </Pill>
                ))}
              </div>
              <Input s={s} value={debtName} onChange={setDebtName} placeholder={cur.who} />
              <Input s={s} value={amount} onChange={setAmount}
                     placeholder={cur.dl ? "Сумма долга, ₽" : "Сумма платежа, ₽"} type="number" step="1" />
              {cur.dl && (
                <Input s={s} value={debtDeadline} onChange={setDebtDeadline} placeholder="Дедлайн (например «до июня»)" />
              )}
              <SubmitBtn
                s={s}
                disabled={!valid || busy}
                label={submitLabel}
                onClick={onSubmit(async () => {
                  await apiPost("/api/finance/debt", {
                    name: debtName.trim(),
                    amount: total,
                    deadline: cur.dl ? debtDeadline.trim() : "",
                    direction: debtDir,
                  });
                })}
              />
            </>
          );
        })()
      ) : (
        <>
          <div style={{ position: "relative" }}>
            <Input s={s} value={amount} onChange={setAmount} placeholder={
              type === "expense" && splits.length > 0 ? "Общая сумма, ₽" : "Сумма, ₽"
            } type="number" step="1" />
            <div onClick={comingSoon} style={{
              position: "absolute", right: 10, top: "50%", transform: "translateY(-50%)",
              cursor: "pointer", opacity: 0.5, fontSize: fs(16),
            }}><Icon name="mic" /></div>
          </div>
          {type !== "practice_income" && (
            <>
              <div style={{ fontSize: fs(11), color: s.tS }}>
                {type === "expense" && splits.length > 0 ? "Остаток → категория" : "Категория"}
              </div>
              <PillSelect s={s} value={cat} onChange={setCat} options={catsForType} />
            </>
          )}
          <div style={{ position: "relative" }}>
            <Input s={s} value={desc} onChange={setDesc} placeholder={
              type === "practice_income" ? "Клиент / расклад" : "Описание"
            } />
            <div style={{
              position: "absolute", right: 10, top: "50%", transform: "translateY(-50%)",
              display: "flex", gap: 6, alignItems: "center",
            }}>
              {type === "expense" && (
                <div onClick={addSplit} title="Добавить подкатегорию" style={{
                  cursor: "pointer", color: s.acc, fontSize: fs(20), fontWeight: 600, lineHeight: 1,
                  padding: "0 4px",
                }}>+</div>
              )}
              <div onClick={comingSoon} style={{ cursor: "pointer", opacity: 0.5, fontSize: fs(16) }}><Icon name="photo" /></div>
            </div>
          </div>

          {type === "expense" && splits.map((row, i) => (
            <div key={i} style={{
              display: "flex", flexDirection: "column", gap: 6,
              padding: "8px 10px", background: s.card, border: `1px solid ${s.brd}`,
              borderRadius: 10,
            }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div style={{ fontSize: fs(10), color: s.tS }}>Подкатегория #{i + 1}</div>
                <div onClick={() => rmSplit(i)} style={{
                  cursor: "pointer", color: s.tS, fontSize: fs(18), lineHeight: 1,
                }}>×</div>
              </div>
              <Input s={s} value={row.amount} onChange={(v) => updSplit(i, { amount: v })}
                     placeholder="Сумма, ₽" type="number" step="1" />
              <PillSelect s={s} value={row.cat} onChange={(v) => updSplit(i, { cat: v })}
                          options={expenseCats} />
              <Input s={s} value={row.desc} onChange={(v) => updSplit(i, { desc: v })}
                     placeholder="Описание" />
            </div>
          ))}

          {type === "expense" && splits.length > 0 && (
            <div style={{ fontSize: fs(11), color: remainder > 0 ? s.tS : s.red }}>
              Остаток «{cat || "—"}»: {remainder.toLocaleString("ru-RU")} ₽
              {remainder <= 0 && " (сумма подкатегорий больше общей)"}
            </div>
          )}

          <SubmitBtn
            s={s}
            disabled={!valid || busy}
            label={submitLabel}
            onClick={onSubmit(async (idemKey) => {
              const bot = (botType === "arcana" || type === "practice_income") ? "arcana" : "nexus";
              if (type === "expense" && splits.length > 0) {
                for (let i = 0; i < splits.length; i++) {
                  const row = splits[i];
                  await apiPost("/api/finance", {
                    type: "expense",
                    amount: parseFloat(row.amount),
                    cat: row.cat,
                    desc: row.desc || "",
                    bot,
                  }, { idempotencyKey: idemKey ? `${idemKey}-split-${i}` : undefined });
                }
                await apiPost("/api/finance", {
                  type: "expense",
                  amount: remainder,
                  cat,
                  desc,
                  bot,
                }, { idempotencyKey: idemKey ? `${idemKey}-remainder` : undefined });
              } else {
                await apiPost("/api/finance", {
                  type,
                  amount: total,
                  cat: needsCat ? cat : (cat || null),
                  desc,
                  bot,
                }, { idempotencyKey: idemKey });
              }
            })}
          />
        </>
      )}
    </div>
  );
}

const REMINDER_OPTIONS = [
  { k: "60", label: "За 1 час" },
  { k: "30", label: "За 30 мин" },
  { k: "0", label: "В момент" },
  { k: "custom", label: "Кастом" },
];

export function TaskForm({ s, onSubmit, busy }) {
  const [title, setTitle] = useState("");
  const [cat, setCat] = useState("");
  const [prio, setPrio] = useState("⚪");
  const [date, setDate] = useState("");
  const [time, setTime] = useState("");
  const [wantsReminder, setWantsReminder] = useState(false);
  const [reminderKey, setReminderKey] = useState("30");
  const [reminderCustom, setReminderCustom] = useState("");
  const [cats, setCats] = useState([]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=task");
        if (!cancelled && r?.categories) setCats(r.categories);
      } catch (_) { /* ignore */ }
    })();
    return () => { cancelled = true; };
  }, []);

  const valid = title.trim().length > 0;
  const comingSoon = () => notify("Coming soon");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ position: "relative" }}>
        <Input s={s} value={title} onChange={setTitle} placeholder="Название задачи" />
        <div onClick={comingSoon} style={{
          position: "absolute", right: 10, top: "50%", transform: "translateY(-50%)",
          cursor: "pointer", opacity: 0.5, fontSize: fs(16),
        }}><Icon name="mic" /></div>
      </div>
      <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
      {cats.length > 0 ? (
        <PillSelect s={s} value={cat} onChange={setCat} options={cats} />
      ) : (
        <Input s={s} value={cat} onChange={setCat} placeholder="Дом" />
      )}
      <div style={{ fontSize: fs(11), color: s.tS }}>Приоритет</div>
      <PillSelect s={s} value={prio} onChange={setPrio} options={PRIOS} />
      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}>
          <Input s={s} value={date} onChange={setDate} placeholder="Дата" type="date" />
        </div>
        <div style={{ flex: 1 }}>
          <Input s={s} value={time} onChange={setTime} placeholder="чч:мм" type="time" />
        </div>
      </div>
      <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: fs(12), color: s.text, cursor: "pointer" }}>
        <input type="checkbox" checked={wantsReminder} onChange={(e) => setWantsReminder(e.target.checked)} />
        Напоминание
      </label>
      {wantsReminder && (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {REMINDER_OPTIONS.map((r) => (
              <Pill key={r.k} s={s} active={reminderKey === r.k} onClick={() => setReminderKey(r.k)}>
                {r.label}
              </Pill>
            ))}
          </div>
          {reminderKey === "custom" && (
            <Input s={s} value={reminderCustom} onChange={setReminderCustom} placeholder="Минут до задачи, например 15" type="number" />
          )}
        </>
      )}
      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : "Добавить задачу"}
        onClick={onSubmit(async (idemKey) => {
          // Собираем дату+время в ISO, если есть
          let dateValue = date || null;
          if (date && time) {
            dateValue = `${date}T${time}:00`;
          }
          // #373: «🔔 Напоминание» раньше показывалось, но не отправлялось. Считается от срока
          // задачи, поэтому нужны и дата, и время — иначе ошибка в форме, а не тихая потеря.
          let reminderMin = null;
          if (wantsReminder) {
            if (!date || !time) throw new Error("Для напоминания укажи дату и время задачи");
            reminderMin = reminderKey === "custom" ? parseInt(reminderCustom, 10) : parseInt(reminderKey, 10);
            if (!Number.isInteger(reminderMin) || reminderMin < 0) {
              throw new Error("Укажи, за сколько минут напомнить");
            }
          }
          await apiPost("/api/tasks", {
            title: title.trim(),
            cat: cat || null,
            prio,
            date: dateValue,
            reminder_min: reminderMin,
          }, { idempotencyKey: idemKey });
        })}
      />
    </div>
  );
}

export function TaskEditForm({ s, task, busy, onSave }) {
  const [title, setTitle] = useState(task?.title || "");
  const [cat, setCat] = useState(task?.cat || "");
  const [prio, setPrio] = useState(task?.prio || "⚪");
  // Дедлайн и напоминание редактируются раздельно, пред-заполнено из ADAPTED
  // объекта задачи (adaptTasks, src/adapters.js) — там `date`/`time` уже
  // ЧЕЛОВЕКОЧИТАЕМЫЕ строки для карточки ("23 августа"), а сырые ISO/HH:MM
  // под форму редактирования лежат отдельно: deadlineDateRaw, deadlineTime,
  // reminderDateRaw, reminderTimeRaw. Раньше здесь читались task?.deadline/
  // task?.reminder/task?.reminder_time — таких ключей на адаптированном
  // объекте нет вообще (ни формат "23 августа", ни ISO под них не
  // подходит) — state молча уходил в "" на каждое открытие формы, отсюда и
  // "дедлайн 5 утра" (пусто → сервер сам подставлял время), и "напоминание
  // вообще не показывается".
  const [date, setDate] = useState(task?.deadlineDateRaw || "");
  const [dlTime, setDlTime] = useState(task?.deadlineTime || "");
  const [remDate, setRemDate] = useState(task?.reminderDateRaw || "");
  const [remTime, setRemTime] = useState(task?.reminderTimeRaw || "");
  // #249: длительность в минутах — используется в booking busy-калькуляторе
  // (core/booking/busy.py) вместо дефолтного 1ч. Пусто = дефолт (не трогаем).
  const [duration, setDuration] = useState(
    task?.duration_min != null ? String(task.duration_min) : ""
  );
  const [cats, setCats] = useState([]);
  // «Для ситтера»: задача входит в расписание ситтера (ставится сразу, при ошибке откатывается).
  const [forSitter, setForSitter] = useState(!!task?.forSitter);
  const [sitterErr, setSitterErr] = useState("");
  const toggleSitter = async (next) => {
    if (busy) return;
    setForSitter(next); setSitterErr("");
    try { await apiPost(`/api/tasks/${task.id}/sitter`, { for_sitter: next }); }
    catch (e) { setForSitter(!next); setSitterErr(e.message || "не получилось"); }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=task");
        if (!cancelled && r?.categories) {
          const list = r.categories.slice();
          if (task?.cat && !list.includes(task.cat)) list.unshift(task.cat);
          setCats(list);
        }
      } catch (_) { /* ignore */ }
    })();
    return () => { cancelled = true; };
  }, [task?.cat]);

  // Менять можно что угодно — достаточно непустого названия.
  const valid = title.trim().length > 0;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Input s={s} value={title} onChange={setTitle} placeholder="Название задачи" />
      <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
      {cats.length > 0 ? (
        <PillSelect s={s} value={cat} onChange={setCat} options={cats} />
      ) : (
        <Input s={s} value={cat} onChange={setCat} placeholder="Дом" />
      )}
      <div style={{ fontSize: fs(11), color: s.tS }}>Приоритет</div>
      <PillSelect s={s} value={prio} onChange={setPrio} options={PRIOS} />
      <div style={{ fontSize: fs(11), color: s.tS }}>Дедлайн</div>
      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}>
          <Input s={s} value={date} onChange={setDate} placeholder="Дата" type="date" />
        </div>
        <div style={{ flex: 1 }}>
          <Input s={s} value={dlTime} onChange={setDlTime} placeholder="чч:мм" type="time" />
        </div>
      </div>
      <div style={{ fontSize: fs(11), color: s.tS }}>Напоминание</div>
      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}>
          <Input s={s} value={remDate} onChange={setRemDate} placeholder="Дата" type="date" />
        </div>
        <div style={{ flex: 1 }}>
          <Input s={s} value={remTime} onChange={setRemTime} placeholder="чч:мм" type="time" />
        </div>
      </div>
      {task?.id != null && (
        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: fs(12), color: s.text, cursor: "pointer" }}>
          <input type="checkbox" checked={forSitter} onChange={(e) => toggleSitter(e.target.checked)} />
          В расписании ситтера
        </label>
      )}
      {sitterErr && <div style={{ fontSize: fs(12), color: s.red }}>{sitterErr}</div>}
      <div style={{ fontSize: fs(11), color: s.tS }}>⏱ Длительность (мин)</div>
      <Input s={s} value={duration} onChange={setDuration} placeholder="занимает ~1ч, если пусто" type="number" />
      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : "Сохранить"}
        onClick={() => {
          // Напоминание трогаем только если юзер задал его дату или время —
          // иначе правка одного дедлайна не должна молча создавать «напоминание».
          const wantsReminder = !!(remDate || remTime);
          // Дата без времени → дефолт 09:00 (как в боте). reminder_date пуст →
          // бэкенд берёт дату дедлайна как якорь.
          const rTime = wantsReminder ? (remTime || "09:00") : null;
          const initialDuration = task?.duration_min != null ? String(task.duration_min) : "";
          onSave({
            title: title.trim(),
            cat: cat || null,
            prio,
            date: date || null,
            deadline_time: date ? (dlTime || null) : null,
            reminder_date: wantsReminder ? (remDate || null) : null,
            time: rTime,
            duration_min: duration ? parseInt(duration, 10) : null,
            explicit_duration: duration !== initialDuration,
          });
        }}
      />
    </div>
  );
}

// «Запомни» упёрлось в неоднозначность: тёзки → выбрать, неизвестное имя → создать карточку? (бот делает то же кнопками)
function MemoryAsk({ s, ask, onDone }) {
  const [busy, setBusy] = useState(false);
  const [rel, setRel] = useState(null);       // после создания карточки: id человека, ждём «кто это»
  const RELS = [["friend", "друг"], ["family", "семья"], ["colleague", "коллега"], ["neighbor", "сосед"], ["ex", "бывший"], ["other", "другое"]];
  const send = async (choice, keepOpen) => {
    setBusy(true);
    try {
      const r = await apiPost("/api/memory/route/finish", { ask, choice });
      if (keepOpen && r.person_id) setRel(r.person_id); else onDone();
    } catch (e) { notify(`Не получилось: ${e.message}`); } finally { setBusy(false); }
  };
  const chip = (label, onClick) => (
    <div key={label} onClick={busy ? undefined : onClick} style={{ minHeight: 44, padding: "0 14px", display: "inline-flex", alignItems: "center", borderRadius: 14, border: `1px solid ${s.brd}`, color: s.text, fontSize: fs(13), fontWeight: 600, cursor: "pointer" }}>{label}</div>
  );
  if (rel) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ color: s.text, fontSize: fs(13) }}>Карточка создана. Кто это?</div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {RELS.map(([k, l]) => chip(l, async () => { try { await apiPatch(`/api/people/${rel}`, { relation: k }); } catch (_) { /* не критично */ } onDone(); }))}
          {chip("Пропустить", onDone)}
        </div>
      </div>
    );
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ color: s.text, fontSize: fs(13), lineHeight: 1.4 }}>
        {ask.kind === "ask_subject" ? "Это про тебя?"
          : ask.kind === "choose_person" ? `Какой из них — «${ask.link}»?` : `Не знаю «${ask.name}». Создать карточку?`}
        <div style={{ opacity: 0.8, marginTop: 4 }}>{ask.fact}</div>
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {ask.kind === "choose_person"
          ? ask.candidates.map((c) => chip(c.label, () => send({ person_id: c.id })))
          : ask.kind === "ask_subject"
            ? chip("Это про меня", () => send({ self: true }))
            : chip("Да", () => send({ create: true }, true))}
        {chip(ask.kind === "ask_person" ? "Нет" : "В «Разное»", () => send({ misc: true }))}
      </div>
    </div>
  );
}

export function NoteForm({ s, onSubmit, busy, onDone }) {
  const [ask, setAsk] = useState(null);
  const [text, setText] = useState("");
  const [cat, setCat] = useState("");
  const [cats, setCats] = useState([]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=memory");
        if (!cancelled && r?.categories) setCats(r.categories);
      } catch (_) { /* ignore */ }
    })();
    return () => { cancelled = true; };
  }, []);
  const valid = text.trim().length > 0;
  const comingSoon = () => notify("Coming soon");
  if (ask) return <MemoryAsk s={s} ask={ask} onDone={onDone} />;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ position: "relative" }}>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Текст заметки / записи в память"
          rows={4}
          style={{
            background: s.card,
            border: `1px solid ${s.brd}`,
            borderRadius: 10,
            padding: "10px 12px",
            color: s.text,
            fontFamily: B,
            fontSize: fs(13),
            outline: "none",
            width: "100%",
            resize: "vertical",
          }}
        />
        <div onClick={comingSoon} style={{
          position: "absolute", right: 10, top: 10,
          cursor: "pointer", opacity: 0.5, fontSize: fs(16),
        }}><Icon name="mic" /></div>
      </div>
      <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
      <PillSelect s={s} value={cat} onChange={setCat} options={cats} />
      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : "Сохранить"}
        onClick={onSubmit(async (idemKey) => {
          const res = await apiPost("/api/memory", {
            text: text.trim(),
            cat: cat || null,
          }, { idempotencyKey: idemKey });
          if (res && res.ask) {
            setAsk(res.ask);
            const stop = new Error("ask"); stop.keepOpen = true; throw stop;
          }
        })}
      />
    </div>
  );
}

export function ListAddForm({ s, onSubmit, busy }) {
  const [type, setType] = useState("buy");
  const [names, setNames] = useState([""]);
  const [cat, setCat] = useState("");
  const [qty, setQty] = useState("");
  const [expires, setExpires] = useState("");
  const [location, setLocation] = useState("");
  const [note, setNote] = useState("");
  const [cats, setCats] = useState([]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=list");
        if (!cancelled && r?.categories) setCats(r.categories);
      } catch (_) { /* ignore */ }
    })();
    return () => { cancelled = true; };
  }, []);

  const validNames = names.map((n) => n.trim()).filter((n) => n.length > 0);
  const valid = validNames.length > 0;

  const setNameAt = (i, v) => {
    const next = [...names];
    next[i] = v;
    setNames(next);
  };
  const addRow = () => { if (names.length < 20) setNames([...names, ""]); };
  const removeRow = (i) => { if (names.length > 1) setNames(names.filter((_, idx) => idx !== i)); };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(11), color: s.tS }}>Тип</div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        <Pill s={s} active={type === "buy"} onClick={() => setType("buy")}>Покупки</Pill>
        <Pill s={s} active={type === "inv"} onClick={() => setType("inv")}>Инвентарь</Pill>
      </div>

      {names.map((nm, i) => (
        <div key={i} style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <div style={{ flex: 1 }}>
            <Input s={s} value={nm} onChange={(v) => setNameAt(i, v)}
                   placeholder={names.length > 1 ? `Название #${i + 1}` : "Название"} />
          </div>
          {names.length > 1 && (
            <div onClick={() => removeRow(i)} style={{
              cursor: "pointer", color: s.tS, fontSize: fs(18), padding: "0 6px",
            }}>×</div>
          )}
        </div>
      ))}
      {names.length < 20 && (
        <div onClick={addRow} style={{
          fontSize: fs(12), color: s.acc, cursor: "pointer", textAlign: "center", padding: "4px 0",
        }}>+ добавить ещё</div>
      )}

      <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
      <PillSelect s={s} value={cat} onChange={setCat} options={cats.map((c) => ({ value: c, label: catName(c) }))} />
      {type === "inv" && (
        <>
          <div style={{ display: "flex", gap: 6 }}>
            <div style={{ flex: 1 }}>
              <Input s={s} value={qty} onChange={setQty} placeholder="Количество" type="number" />
            </div>
            <div style={{ flex: 1 }}>
              <Input s={s} value={expires} onChange={setExpires} placeholder="Срок годности" type="date" />
            </div>
          </div>
          <Input s={s} value={location} onChange={setLocation} placeholder="Где хранится" />
        </>
      )}
      <Input s={s} value={note} onChange={setNote} placeholder="Примечание (опционально)" />

      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : (validNames.length > 1 ? `Добавить ${validNames.length} шт.` : "Добавить")}
        onClick={onSubmit(async (idemKey) => {
          const noteCombined = [location && `место: ${location}`, note].filter(Boolean).join(" · ") || null;
          for (let i = 0; i < validNames.length; i++) {
            await apiPost("/api/lists", {
              type,
              name: validNames[i],
              cat: cat || null,
              qty: qty ? parseFloat(qty) : null,
              expires: expires || null,
              note: noteCombined,
            }, { idempotencyKey: idemKey ? `${idemKey}-${i}` : undefined });
          }
        })}
      />
    </div>
  );
}
