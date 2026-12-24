// miniapp/frontend/src/adapters.js
// Превращают ответ API в форму, которую ожидают MOCK-компоненты.
// Один экран = одна adapt*-функция. Новые добавляем сюда же.

const RU_MONTH_SHORT = [
  'янв', 'фев', 'мар', 'апр', 'май', 'июн',
  'июл', 'авг', 'сен', 'окт', 'ноя', 'дек',
]
const RU_MONTH_FULL = [
  'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
  'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
]

function parseIsoDate(iso) {
  if (!iso || typeof iso !== 'string') return null
  // "2026-04-27" → Date at local midnight
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (!m) return null
  const [, y, mo, d] = m
  return new Date(+y, +mo - 1, +d)
}

// "27 апр" если текущий год, иначе "15 мая 2027"
export function formatShortDate(iso, now = new Date()) {
  const dt = parseIsoDate(iso)
  if (!dt) return iso || ''
  const day = dt.getDate()
  const mo = RU_MONTH_SHORT[dt.getMonth()]
  const year = dt.getFullYear()
  return year === now.getFullYear() ? `${day} ${mo}` : `${day} ${mo} ${year}`
}

// "22 апреля, вт" (weekday уже приходит из API)
export function formatFullDate(iso, weekday) {
  const dt = parseIsoDate(iso)
  if (!dt) return iso || ''
  const day = dt.getDate()
  const mo = RU_MONTH_FULL[dt.getMonth()]
  return weekday ? `${day} ${mo}, ${weekday}` : `${day} ${mo}`
}

const RU_MONTH_NAME_NOM = [
  'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
  'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь',
]

// "2026-04" → "Апрель 2026"
export function formatMonth(iso) {
  if (!iso || typeof iso !== 'string') return ''
  const [y, m] = iso.split('-').map(Number)
  if (!y || !m) return iso
  return `${RU_MONTH_NAME_NOM[m - 1]} ${y}`
}

// Универсальный formatDate — mode: "short" | "full" | "auto" (default full)
export function formatDate(iso, mode = 'full', now = new Date()) {
  const dt = parseIsoDate(iso)
  if (!dt) return iso || ''
  const day = dt.getDate()
  const year = dt.getFullYear()
  const sameYear = year === now.getFullYear()
  if (mode === 'short') {
    const mo = RU_MONTH_SHORT[dt.getMonth()]
    return sameYear ? `${day} ${mo}` : `${day} ${mo} ${year}`
  }
  const mo = RU_MONTH_FULL[dt.getMonth()]
  return sameYear ? `${day} ${mo}` : `${day} ${mo} ${year}`
}

// "every_2d" → "каждые 2 дня", "every_1d" → "каждый день", "every_7d" → "каждую неделю"
// Также маппит русские значения Notion "Ежедневно"/"Еженедельно"/... в короткую форму.
const _RU_REPEAT_MAP = {
  'ежедневно': 'каждый день',
  'ежедневный': 'каждый день',
  'еженедельно': 'каждую неделю',
  'еженедельный': 'каждую неделю',
  'ежемесячно': 'каждый месяц',
  'ежемесячный': 'каждый месяц',
  'ежегодно': 'каждый год',
}
export function formatRepeat(raw) {
  if (!raw) return ''
  const s = String(raw).trim()
  const m = s.match(/^every_(\d+)d$/)
  if (m) {
    const n = parseInt(m[1], 10)
    if (n === 1) return 'каждый день'
    if (n === 7) return 'каждую неделю'
    if (n === 14) return 'каждые 2 недели'
    const mod = n % 10
    const tail = mod === 1 && n !== 11 ? 'день' : 'дня'
    return `каждые ${n} ${tail}`
  }
  const ruKey = s.toLowerCase().replace(/^[^\p{L}]+/u, '')
  if (_RU_REPEAT_MAP[ruKey]) return _RU_REPEAT_MAP[ruKey]
  return s
}

// "08:00|every_1d" → "08:00", "08:00" → "08:00", null → null
function _repeatDisplayTime(repeatTime) {
  if (!repeatTime) return null
  const s = String(repeatTime).trim()
  const t = s.includes('|') ? s.split('|')[0].trim() : s
  return t || null
}

// #57: интервал повтора из «17:00|every_2d» → «every_2d» → «каждые 2 дня».
// Если интервала нет (только время) — fallback на Notion-select поле «Повтор».
// Иконка 🔄 в карточке должна показывать интервал, не дублировать время.
function _repeatDisplayInterval(repeatTime, repeatSelect) {
  const s = repeatTime ? String(repeatTime).trim() : ''
  if (s.includes('|')) {
    const parts = s.split('|')
    const ivl = (parts[1] || '').trim()
    if (ivl) return formatRepeat(ivl)
  }
  if (repeatSelect) return formatRepeat(repeatSelect)
  return ''
}

// 60 → "за 1 ч", 30 → "за 30 мин", 90 → "за 1 ч 30 мин", 120 → "за 2 ч"
export function formatReminder(minutes) {
  if (!minutes || minutes <= 0) return null
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h === 0) return `за ${m} мин`
  if (m === 0) return `за ${h} ч`
  return `за ${h} ч ${m} мин`
}

// ── /api/today → MOCK.today shape ──────────────────────────────────────────

export function adaptToday(data) {
  if (!data) return null
  const todayIso = data.date || ''
  const todayTasksRaw = (data.tasks || []).filter(
    (x) => !x.date || !todayIso || x.date <= todayIso,
  )
  return {
    date: formatFullDate(data.date, data.weekday),
    streak: data.streak?.current ?? 0,
    streakBest: data.streak?.best ?? 0,
    streakLastDate: data.streak?.last_activity_date ?? null,
    todayIso,
    budgetDay: data.budget?.day ?? 0,
    spentDay: data.budget?.spent_today ?? 0,
    // «Свободно» — накопительный остаток дискреционных лимитов за период
    // (отдельно от «Бюджета дня»); см. today.py:_discretionary_free
    discretionaryFree: data.budget?.discretionary_free ?? 0,
    overdue: (data.overdue || []).map((o) => ({
      id: o.id,
      title: o.title,
      cat: o.cat || '',
      prio: o.prio || '⚪',
      days: o.days_ago,
    })),
    scheduled: (data.scheduled || []).map((x) => {
      // wave8.8: client-side safety — если бэкенд прислал "HH:MM|every_Nd"
      // (старый непарсенный формат), разбираем здесь.
      // wave8.44: парсенный из time интервал — источник истины (там реальный
      // every_Nd), колонка «Повтор» в Notion может быть stale ("Ежедневно").
      let rawTime = x.time || ''
      let repeat = x.repeat || ''
      if (rawTime && rawTime.includes('|')) {
        const [t, r] = rawTime.split('|', 2)
        rawTime = (t || '').trim()
        if (r) repeat = r.trim()
      }
      return {
        id: x.id,
        title: x.title,
        cat: x.cat || '',
        prio: x.prio || '⚪',
        time: rawTime,
        timeOrigin: x.time_origin || null,
        rem: formatReminder(x.reminder_min),
        rpt: repeat ? `🔄 ${formatRepeat(repeat)}` : undefined,
        streak: x.streak || 0,
      }
    }),
    tasks: todayTasksRaw.map((x) => {
      const ivl = _repeatDisplayInterval(x.repeat_time, x.repeat)
      return {
        id: x.id,
        title: x.title,
        cat: x.cat || '',
        prio: x.prio || '⚪',
        date: formatDate(x.date, 'full'),
        deadlineTime: x.deadline_time || null,
        reminderTime: x.reminder_time || null,
        deadlineTimeOrigin: x.deadline_time_origin || null,
        reminderTimeOrigin: x.reminder_time_origin || null,
        rpt: ivl ? `🔄 ${ivl}` : undefined,
      }
    }),
    noDate: (data.no_date || []).map((x) => {
      const ivl = _repeatDisplayInterval(x.repeat_time, x.repeat)
      return {
        id: x.id,
        title: x.title,
        cat: x.cat || '',
        prio: x.prio || '⚪',
        daysSinceCreated: x.days_since_created ?? null,
        rpt: ivl ? `🔄 ${ivl}` : undefined,
      }
    }),
    // Счётчик «Мой день» 0/N — только дедлайн/напоминание на сегодня
    // (scheduled + today_no_time); задачи без даты (noDate) не в счёте.
    progressTotal: data.progress_total
      ?? ((data.scheduled || []).length + (data.tasks || []).length),
    adhdTip: data.adhd_tip || '',
  }
}

// Полное имя категории из объекта cat_from_notion {emoji, name, full} / строки
export function catFull(cat) {
  if (!cat) return ''
  if (typeof cat === 'string') return cat
  return cat.full || cat.name || cat.emoji || ''
}

export function catEmoji(cat) {
  if (!cat) return ''
  if (typeof cat === 'string') {
    const m = cat.match(/^\S+/)
    return m ? m[0] : ''
  }
  return cat.emoji || ''
}

// ── /api/arcana/today → shape для ArDay ────────────────────────────────────

export function adaptArcanaToday(data) {
  if (!data) return null
  return {
    date: formatFullDate(data.date, data.weekday),
    moon: data.moon || { glyph: '🌑', name: '—', days: 0, illum: 0 },
    sessionsToday: (data.sessions_today || []).map((x) => ({
      id: x.id,
      time: x.time || '',
      client: x.client,
      client_id: x.client_id,
      self_client: x.self_client,
      type: x.type || '',
      area: Array.isArray(x.area) ? x.area.join(', ') : (x.area || ''),
      status: x.status || 'upcoming',
    })),
    worksToday: (data.works_today || []).map((w) => ({
      id: w.id,
      title: w.title,
      cat: (w.cat && (w.cat.full || w.cat.name)) || '',
      prio: w.prio || '⚪',
      time: w.time || null,
    })),
    worksOverdue: (data.works_overdue || []).map((w) => ({
      id: w.id,
      title: w.title,
      cat: (w.cat && (w.cat.full || w.cat.name)) || '',
      prio: w.prio || '⚪',
      days_ago: w.days_ago || 0,
    })),
    unchecked30d: data.unchecked_30d ?? 0,
    accuracy: data.accuracy ?? 0,
    monthBlock: {
      label: data.month_stats?.label || '',
      inc: data.month_stats?.income ?? 0,
      supplies: data.month_stats?.supplies ?? 0,
      accuracy: data.month_stats?.accuracy ?? 0,
      sessions: data.month_stats?.sessions ?? 0,
    },
  }
}

// ── /api/tasks → MOCK.tasks shape ─────────────────────────────────────────

export function adaptTasks(data) {
  if (!data) return []
  return (data.tasks || []).map((t) => {
    let time = t.deadline_time || null
    let repeat = t.repeat || ''
    if (time && time.includes('|')) {
      const [tm, r] = time.split('|', 2)
      time = (tm || '').trim() || null
      if (r) repeat = r.trim()
    }
    // #57: 🔄 показывает интервал повтора (every_2d → «каждые 2 дня»),
    // а не время — оно уже отрисовано иконкой Bell как reminderTime.
    const ivl = _repeatDisplayInterval(t.repeat_time, repeat)
    // Дата напоминания показывается, только если отличается от дедлайна
    // (иначе день уже виден в 📅) — без неё «🔔 12:00» выглядело как
    // потерянная дата.
    const showRemDate = t.reminder && (!t.deadline || t.reminder !== t.deadline)
    return {
      id: t.id,
      title: t.title || '',
      note: t.note || null,
      forSitter: !!t.for_sitter,
      cat: catFull(t.cat),
      prio: t.prio || '⚪',
      status: t.status || 'active',
      date: t.deadline ? formatDate(t.deadline, 'full') : null,
      time,
      deadlineTime: t.deadline_time || null,
      reminderTime: t.reminder_time || null,
      // зона постановки ≠ текущая → исходное время рядом: «14:00 МСК» (docs/specs/TIMEZONE.md)
      timeOrigin: t.deadline_time_origin || null,
      reminderTimeOrigin: t.reminder_time_origin || null,
      reminderDate: showRemDate ? formatDate(t.reminder, 'full') : null,
      // raw ISO (YYYY-MM-DD / HH:MM) для пред-заполнения формы редактирования
      deadlineDateRaw: t.deadline || null,
      reminderDateRaw: t.reminder || null,
      reminderTimeRaw: t.reminder_time || null,
      rpt: ivl ? `🔄 ${ivl}` : undefined,
      streak: t.streak || 0,
      closedAt: t.closed_at || null,
      // #374: повтор отмечен сегодня (по поясу пользователя) → «✓ сегодня, следующий раз …»
      doneToday: !!t.done_today,
      nextDate: t.next_date ? formatDate(t.next_date, 'full') : null,
      duration_min: t.duration_min != null ? t.duration_min : null,
    }
  })
}

// ── /api/finance — 4 view-adapt ───────────────────────────────────────────

export function adaptFinanceToday(data) {
  if (!data) return { total: 0, items: [], budget: null, date: null }
  return {
    total: data.total ?? 0,
    items: (data.items || []).map((x) => ({
      id: x.id,
      desc: x.desc || '',
      cat: catFull(x.cat),
      amt: x.amt ?? 0,
    })),
    budget: data.budget || null,
    date: data.date ?? null,  // дата, за которую отдан total/items (навигация по дням)
  }
}

export function adaptFinanceMonth(data) {
  if (!data) return { inc: 0, exp: 0, balance: 0, cats: [] }
  return {
    inc: data.income ?? 0,
    exp: data.expense ?? 0,
    balance: data.balance ?? 0,
    cats: (data.by_category || []).map((c) => ({
      name: catFull(c.cat),
      raw: c.cat,  // wave6: исходная структура категории для drill-down
      spent: c.spent ?? 0,
      limit: c.limit ?? null,
      pct: c.pct ?? null,
    })),
  }
}

export function adaptFinanceLimits(data) {
  if (!data) return []
  return (data.categories || []).map((c) => ({
    name: catFull(c.cat),
    raw: c.cat,  // wave7.5.2: для drill-down
    spent: c.spent ?? 0,
    limit: c.limit ?? 0,
    pct: c.pct ?? 0,
    zone: c.zone || 'green',
  }))
}

export function adaptFinanceGoals(data) {
  if (!data) return { debts: [], debtsIncoming: [], goals: [], closedDebts: [], closedGoals: [] }
  return {
    debts: (data.debts || []).map((d) => ({
      n: d.name,
      kind: d.kind || 'i_owe',
      total: d.total ?? 0,
      left: d.left ?? d.total ?? 0,
      by: d.by || '—',
      note: d.note || '',
      monthly: d.monthly_payment ?? 0,
      schedule: d.schedule || [],
      ends: d.ends || null,
      takenAt: d.taken_at || null,
    })),
    // #123: «мне должны» (kind=they_owe) — актив, не влияет на бюджет
    debtsIncoming: (data.debts_incoming || []).map((d) => ({
      n: d.name,
      kind: 'they_owe',
      total: d.total ?? 0,
      by: d.by || '—',
    })),
    goals: (data.goals || []).map((g) => ({
      id: g.id || '',
      n: g.name,
      t: g.target ?? 0,
      s: g.saved ?? 0,               // #205: реальное накопление
      after: g.after || '—',
      monthly: g.monthly ?? 0,
    })),
    closedDebts: (data.closed_debts || []).map((d) => ({
      n: d.name,
      total: d.total ?? 0,
      monthly: d.monthly_payment ?? 0,
      note: d.note || '',
      closedAt: d.closed_at || null,
    })),
    closedGoals: (data.closed_goals || []).map((g) => ({
      id: g.id || '',
      n: g.name,
      t: g.target ?? 0,
      monthly: g.monthly ?? 0,
      saved: g.saved ?? 0,
      status: g.status || 'dropped',   // achieved | dropped
      closedAt: g.closed_at || null,
    })),
  }
}

// ── /api/finance?view=cushion → экран Подушки ────────────────────────────

// коды core/repos/cushion_table.py; остальное — «вручную»
const CUSHION_SOURCE_LABELS = {
  payday_auto: 'с зарплаты',
  payday_rollback: 'откат начисления',
  overflow: 'перерасход лимита',
  overflow_rollback: 'откат списания',
  windfall_income: 'из дохода',
  debt_overpaid: 'переплата по долгу',
}

export function adaptFinanceCushion(data) {
  if (!data) return { balance: 0, target: null, planned: 0, txs: [], hasMore: false, page: 0 }
  return {
    balance: data.balance ?? 0,
    target: data.target ?? null,
    // взнос из последнего принятого плана (20% дохода в комфортный месяц, 0 в тяжёлый)
    planned: data.planned_contribution ?? 0,
    hasMore: !!data.has_more,
    page: data.page ?? 0,
    txs: (data.transactions || []).map((t) => ({
      amount: t.amount ?? 0,
      sourceLabel: CUSHION_SOURCE_LABELS[t.source] || 'вручную',
      note: t.note || '',
      date: t.created_at || '',
    })),
  }
}

// ── /api/lists → MOCK.lists.{buy,check,inv} shape ─────────────────────────

export function adaptLists(data) {
  if (!data) return []
  const type = data.type
  return (data.items || []).map((x) => {
    const base = {
      id: x.id,
      name: x.name || '',
      cat: catEmoji(x.cat),
      catFull: catFull(x.cat),
      group: x.group || '',
      done: !!x.done,
      // v1.2: полный набор полей (раньше игнорировались)
      price: x.price ?? null,
      pricePlan: x.price_plan ?? null,
      source: x.source ?? null,
      stage: x.stage ?? null,
      note: x.note ?? null,
      priority: x.priority ?? null,
      // #45: сырые значения для sheet-редактирования карточки
      qty: x.qty ?? null,
      expires: x.expires ?? null,
      recurring: !!x.recurring,
      forSitter: !!x.for_sitter,
      sitterHidden: !!x.sitter_hidden,
      location: x.location ?? '',
    }
    if (type === 'inv') {
      return {
        ...base,
        qty: x.qty ?? 1,
        exp: x.expires ? formatShortDate(x.expires) : undefined,
      }
    }
    if (type === 'check' && x.parent) {
      // wave8.47: метаданные родительской задачи для шапки группы
      let time = x.parent.deadline_time || null
      let repeat = x.parent.repeat || ''
      if (time && time.includes('|')) {
        const [tm, r] = time.split('|', 2)
        time = (tm || '').trim() || null
        if (r) repeat = r.trim()
      }
      base.parent = {
        cat: catFull(x.parent.cat),
        prio: x.parent.prio || '⚪',
        date: x.parent.deadline ? formatDate(x.parent.deadline, 'full') : null,
        time,
        rpt: repeat ? `🔄 ${formatRepeat(repeat)}` : undefined,
        reminderMin: x.parent.reminder_min ?? null,
      }
    }
    return base
  })
}

// v1.2: достать summary из ответа /api/lists (план/факт/счётчики).
export function adaptListsSummary(data) {
  if (!data || !data.summary) return null
  const s = data.summary
  return {
    planTotal: s.plan_total ?? 0,
    actualTotal: s.actual_total ?? 0,
    countTotal: s.count_total ?? 0,
    countOpen: s.count_open ?? 0,
    countDone: s.count_done ?? 0,
  }
}

export function formatRub(n) {
  if (n === null || n === undefined) return ''
  const i = Math.round(Number(n) || 0)
  return i.toLocaleString('ru-RU').replace(/ /g, ' ')
}

// ── /api/memory → {items, categories} ─────────────────────────────────────

export function adaptMemory(data) {
  if (!data) return { items: [], categories: [], groups: null }
  return {
    items: (data.items || []).map((m) => ({
      id: m.id,
      text: m.text || '',
      cat: m.cat || '—',
      related: m.related || null,   // #6: связь — мелкой строкой под текстом
      key: m.key || null,           // #6: ключ — там же
      date: m.date || null,         // #6: created_at[:10] — в детализации по тапу
      isCurrent: m.is_current !== false,  // #6: обратимая «неактуально»
      // факт о человеке: кнопка 👥 → карточка; провенанс — в раскрытии
      personId: m.person_id || null,
      personName: m.person_name || null,
      quote: m.source_quote || null,
      platform: m.source_platform || null,
      messageDate: m.source_message_date || null,
      section: m.section || null,            // {code, label}: тема · раздел (ADR-0058)
      subject: m.subject || null,
    })),
    categories: data.categories || [],
    // «💰 Лимит» — сгруппированный спец-вид (Постоянные/Разовые/Лимиты/Доход)
    groups: data.grouped ? (data.groups || []) : null,
  }
}

// ── /api/memory/adhd → {profile, records} ─────────────────────────────────

export function adaptAdhd(data) {
  const empty = { profile: '', groups: { patterns: [], strategies: [], triggers: [], specifics: [] } }
  if (!data) return empty
  const g = data.groups || {}
  return {
    profile: data.profile || '',
    groups: {
      patterns: g.patterns || [],
      strategies: g.strategies || [],
      triggers: g.triggers || [],
      specifics: g.specifics || [],
    },
  }
}

// ── /api/calendar → {[day]: ["emoji title", ...]} ─────────────────────────

export function adaptCalendar(data) {
  if (!data) return {
    tasksByDay: {}, overdueByDay: {},
    holidayDays: [], shortDays: [], workingWeekends: [], holidaysInfo: [],
    month: null,
  }
  const days = data.days || {}
  const tasksByDay = {}
  const overdueByDay = {}
  for (const [day, bucket] of Object.entries(days)) {
    const tasks = bucket.tasks || []
    if (bucket.has_overdue) overdueByDay[Number(day)] = true
    if (tasks.length === 0) continue
    tasksByDay[Number(day)] = tasks.map((t) => ({
      id: t.id,
      title: t.title || '',
      cat: t.cat || '',
      prio: t.prio || '⚪',
      time: t.time || null,
      rpt: t.repeat ? `🔄 ${formatRepeat(t.repeat)}` : undefined,
    }))
  }
  const holidayDays = Array.isArray(data.holiday_days) ? data.holiday_days : []
  const shortDays = Array.isArray(data.short_days) ? data.short_days : []
  const workingWeekends = Array.isArray(data.working_weekends) ? data.working_weekends : []
  const holidaysInfo = Array.isArray(data.holidays_info) ? data.holidays_info : []
  return {
    tasksByDay, overdueByDay,
    holidayDays, shortDays, workingWeekends, holidaysInfo,
    month: data.month || null, days,
  }
}

// ── /api/arcana/sessions → MOCK.sessions brief list ───────────────────────

export function adaptSessionBrief(x) {
  return {
    id: x.id,
    q: x.question || '',
    client: x.client || 'Личный',
    client_id: x.client_id,
    area: Array.isArray(x.area) ? x.area.join(', ') : (x.area || ''),
    deck: x.deck || '',
    type: x.type || '',
    date: x.date ? formatDate(x.date, 'full') : '',
    time: x.date_time || '',
    cards: (x.cards_brief || []).map((name) => ({ name, pos: null, icon: null })),
    done: x.done || '⏳ Не проверено',
    price: x.price ?? 0,
    paid: x.paid ?? 0,
  }
}

export function adaptSessions(data) {
  if (!data) return []
  return (data.sessions || []).map(adaptSessionGroupBrief)
}

// wave8: новая лента — сессии (группа триплетов или одиночный триплет)
export function adaptSessionGroupBrief(x) {
  return {
    slug: x.slug || x.id || '',
    id: x.id || null,                // только для is_solo
    firstTripletId: x.first_triplet_id || x.id || null,
    sessionName: x.session_name || null,
    title: x.ru_title || x.first_question || '—',
    firstQ: x.first_question || '',
    category: x.category || '',
    areas: x.areas || [],
    client: x.client || 'Личный',
    clientId: x.client_id || null,
    clientType: x.client_type || '',
    clientTypeFull: x.client_type_full || '',
    hasBarter: !!x.has_barter,
    type: x.type || '',
    decks: x.decks || [],
    firstDate: x.first_date ? formatDate(x.first_date, 'full') : '',
    lastDate: x.last_date ? formatDate(x.last_date, 'full') : '',
    rawDate: x.first_date || null,
    rawLastDate: x.last_date || null,
    tripletCount: x.triplet_count || 1,
    status: x.status || 'wait',
    breakdown: x.breakdown || { yes: 0, half: 0, no: 0, wait: 0 },
    isSolo: !!x.is_solo,
    done: x.done || '⏳ Не проверено',
  }
}

// wave8: детальный ответ /by-slug/{slug}
export function adaptSessionGroup(data) {
  if (!data) return null
  return {
    slug: data.slug || '',
    sessionName: data.session_name || null,
    subjectId: data.subject_id || null,
    title: data.ru_title || '—',
    firstQ: data.first_question || '',
    category: data.category || '',
    client: data.client || 'Личный',
    clientId: data.client_id || null,
    type: data.type || '',
    areas: data.areas || [],
    decks: data.decks || [],
    firstDate: data.first_date ? formatDate(data.first_date, 'full') : '',
    summary: data.summary || null,
    photoUrl: data.photo_url || null,
    isSolo: !!data.is_solo,
    triplets: (data.triplets || []).map(adaptSessionDetail),
    // #189: только для темы (subject_id) — сессии-события за всё время.
    events: (data.events || []).map(adaptThemeEvent),
  }
}

// #189: одна строка списка «Тема» — сессия-событие (session_name на тот
// момент, дата, N триплетов, статус). slug ведёт на обычный SessionDetail.
export function adaptThemeEvent(x) {
  return {
    slug: x.slug || '',
    sessionName: x.session_name || null,
    date: x.date ? formatDate(x.date, 'full') : '',
    tripletCount: x.triplet_count || 1,
    status: x.status || 'wait',
  }
}

// Полная детализация для SessionDetail
export function adaptSessionDetail(data) {
  if (!data) return null
  return {
    id: data.id,
    q: data.question || '',
    client: data.client || 'Личный',
    client_id: data.client_id,
    area: Array.isArray(data.area) ? data.area.join(', ') : (data.area || ''),
    deck: data.deck || '',
    deckId: data.deck_id || 'rider-waite',
    type: data.type || '',
    date: data.date ? formatDate(data.date) : '',
    // wave6.4: canonical cards with file/en/ru
    cards: (data.cards || []).map((c) => ({
      en: c.en || c.raw || '',
      ru: c.ru || '',
      file: c.file || null,
      matched: !!c.matched,
      pos: c.pos || '',
      icon: c.icon || '',
    })),
    bottomCard: data.bottom_card || null,
    bottom: data.bottom || null,
    interp: data.interpretation || '',
    summary: data.summary || null,
    verdict: data.verdict || 'wait',
    done: data.done || '⏳ Не проверено',
    price: data.price ?? 0,
    paid: data.paid ?? 0,
    debt: data.debt ?? 0,          // #7
    source: data.source || null,  // #7: Источник оплаты
    barterWhat: data.barter_what || null,  // #7
    fromWork: data.from_work || null,      // #10: {id, title} плановой Работы
    fromRitual: data.from_ritual || null,  // #84: {id, title} ритуала-просмотра
    photo_url: data.photo_url || null,
  }
}

// ── /api/arcana/clients → MOCK.clients brief list ─────────────────────────

export function adaptClients(data) {
  if (!data) return { clients: [], total_debt: 0 }
  return {
    total_debt: data.total_debt ?? 0,
    total: data.total ?? 0,
    total_paid_all: data.total_paid_all ?? 0,
    clients: (data.clients || []).map((c) => ({
      id: c.id,
      name: c.name || '',
      initial: c.initial || (c.name || '?')[0],
      status: c.status || '🟢',
      type: c.type || '',
      type_full: c.type_full || '',
      sessions: c.sessions_count ?? 0,
      rituals: c.rituals_count ?? 0,
      debt: c.debt ?? 0,
      barter_count: c.barter_count ?? 0,
      total: c.total_paid ?? 0,
      photoUrl: c.photo_url || null,
      personId: c.person_id || null,
      self: (c.type_full || c.status || '').includes('Self')
        || (c.status || '').includes('Я')
        || (c.name || '').toLowerCase() === 'кай',
    })),
  }
}

export function adaptClientDossier(data) {
  if (!data) return null
  const typeFull = data.type_full || ''
  return {
    id: data.id,
    name: data.name || '',
    initial: data.initial || (data.name || '?')[0],
    status: data.status || '🟢',
    type: data.type || '',
    type_full: typeFull,
    contact: data.contact || '',
    since: data.since ? formatShortDate(data.since) : '—',
    birthday: data.birthday || '',
    request: data.request || '',
    notes: data.notes || '',
    photo_url: data.photo_url || null,
    photos: Array.isArray(data.photos) ? data.photos : [],
    person: data.person || null,               // PR-8: связь с «Людьми» + блок «Из Людей»
    sessions: data.stats?.sessions ?? 0,
    rituals: data.stats?.rituals ?? 0,
    debt: data.stats?.debt ?? 0,
    total: data.stats?.total_paid ?? 0,
    worksActive: data.stats?.works_active ?? 0,
    self: typeFull.includes('Self')
      || (data.name || '').toLowerCase() === 'кай',
    works: (data.works || []).map((w) => ({          // #154 C4
      id: w.id,
      title: w.title || '—',
      category: w.category || null,
      deadline: w.deadline ? formatShortDate(w.deadline) : null,
      priority: w.priority || null,
      done: !!w.done,
    })),
    history: (data.history || []).map((h) => ({
      id: h.id,
      date: h.date ? formatShortDate(h.date) : '—',
      type: h.kind === 'session' ? '🃏' : '🕯️',
      desc: h.desc || '',
      amount: h.amount ?? 0,
      paid: !!h.paid,
    })),
  }
}

// ── /api/arcana/rituals → MOCK.rituals brief list ─────────────────────────

export function adaptRituals(data) {
  if (!data) return []
  return (data.rituals || []).map((r) => ({
    id: r.id,
    name: r.name || '',
    goal: r.goal || '—',
    place: r.place || '—',
    type: r.type || '🌟',
    date: r.date ? formatDate(r.date, 'full') : '',
    result: (r.result || '⏳').split(' ')[0],
    client: r.client || null,
    price: r.price ?? 0,
    paid: r.paid ?? 0,
    debt: r.debt ?? 0,
    source: r.source || null,
    barterWhat: r.barter_what || null,
    fromWork: r.from_work || null,                     // #10
    writtenOff: !!r.consumables_written_off,           // #8
  }))
}

export function adaptRitualDetail(data) {
  if (!data) return null
  return {
    id: data.id,
    name: data.name || '',
    goal: data.goal || '—',
    place: data.place || '—',
    type: data.type || '🌟',
    date: data.date ? formatDate(data.date, 'full') : '',
    result: (data.result || '⏳').split(' ')[0],
    client: data.client || null,
    question: data.question || '',
    price: data.price ?? 0,
    paid: data.paid ?? 0,
    debt: data.debt ?? 0,          // #8
    source: data.source || null,  // #8: Источник оплаты
    barterWhat: data.barter_what || null,
    supplies: (data.supplies || []).map((x) => ({
      name: x.name || '',
      qty: x.qty || '',
      price: x.price ?? 0,
    })),
    time: data.time_min ?? 0,
    offerings: data.offerings || '',
    powers: data.powers || '',
    structure: data.structure || [],
    fromWork: data.from_work || null,                  // #10: {id, title}
    writtenOff: !!data.consumables_written_off,        // #8: расходники списаны
    linkedSessions: data.linked_sessions || [],        // #84: расклады-просмотры
    photo_url: data.photo_url || null,
  }
}

// ── /api/arcana/grimoire → MOCK.grimoire brief list ───────────────────────

export function adaptGrimoire(data) {
  if (!data) return { items: [], categories: [] }
  return {
    items: (data.items || []).map((g) => ({
      id: g.id,
      name: g.name || '',
      cat: g.cat || '—',
      theme: g.theme || '📖',
      themes: g.themes || [],
      themesCount: g.themes_count || 0,
      preview: g.preview || '',
      source: g.source || '',
      verified: !!g.verified,
    })),
    // categories: [{name,count}, ...] — backend отдаёт всегда полный набор опций.
    // Старая форма ['name', ...] поддерживается для обратной совместимости.
    categories: (data.categories || []).map((c) =>
      typeof c === 'string' ? { name: c, count: 0 } : { name: c.name, count: c.count ?? 0 }
    ),
  }
}

export function adaptGrimoireDetail(data) {
  if (!data) return null
  return {
    id: data.id,
    name: data.name || '',
    cat: data.cat || '—',
    themes: data.themes || [],
    content: data.content || '',
    source: data.source || '',
    verified: !!data.verified,
  }
}

// ── /api/arcana/stats → {pct, allVer, months, practice} ───────────────────

export function adaptArcanaStats(data) {
  if (!data) return null
  const pf = data.practice_finance?.current_month || {}
  return {
    pct: data.accuracy_overall ?? 0,
    allVer: data.verified_total ?? 0,
    months: (data.months || []).map((m) => ({
      name: m.name || '',
      total: m.total ?? 0,
      yes: m.yes ?? 0,
      partial: m.partial ?? 0,
      no: m.no ?? 0,
      pending: m.pending ?? 0,
      pct: m.pct ?? 0,
    })),
    practice: {
      inc: pf.income ?? 0,
      exp: pf.expense ?? 0,
      profit: pf.profit ?? 0,
    },
  }
}
