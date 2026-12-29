// A stand-in API with invented data (the same people and cats as in the design reference). Used by the browser scenarios and the screenshots.
export function makeData() {
  const sub = (id, title, done = false) => ({ id, title, done })
  const task = (id, time, title, section, extra = {}) => ({ id, source: 'task', time, title, section, done: false, subtasks: [], cat: section, prio: '🟡', date: '2026-12-23', repeat: '', ...extra })
  const work = (id, time, title, section, subtasks = []) => ({ id, source: 'work', time, title, section, done: false, subtasks, cat: section, prio: '🟡', date: '2026-12-23', repeat: '' })
  const card = (key, question, section, yes, no, open = { section: 'mem' }) => ({
    key, question, section, open,
    yes: { label: yes, path: `/api/answer/${key}`, body: { v: 1 } }, no: no === 'Ещё нет' ? { label: no } : { label: no, path: `/api/answer/${key}`, body: { v: 0 } },
  })
  return {
    nexus: {
      date: '2026-12-23', tz_offset: 3, label: 'Среда, 23 дек', streak: { current: 17, today: false },
      plan: [
        task('1', '11:00', 'Поменять воду', 'Коты'),
        task('2', '15:00', 'Собрать статью', 'Дела', { subtasks: [sub('s1', 'План', true), sub('s2', 'Черновик'), sub('s3', 'Картинки')] }),
        task('3', '19:00', 'Созвон по проекту', 'Заря'),
        task('4', '21:30', 'Маска для волос', 'Ателье'),
      ],
      waiting: [
        card('a', 'Корм кончится через 5 дней. Заказать?', 'Коты', 'Заказала', 'Завтра'),
        card('b', 'Запомнить, что ты любишь план с утра?', 'Память', 'Да', 'Нет'),
        card('c', 'Купить лампочку', 'Дела, просрочено на 2 дн.', 'Сделано', 'На завтра'),
      ],
    },
    arcana: {
      date: '2026-12-23', tz_offset: 3, label: 'Завтра полнолуние',
      moon: { idx: 3, name: 'Растущая луна', days: 14, illum: 98, turn: .46, next: [[4, 'Полнолуние', '2026-12-24'], [6, 'Последняя четверть', '2026-12-30'], [0, 'Новолуние', '2027-01-07'], [2, 'Первая четверть', '2027-01-15']].map(([idx, name, date]) => ({ idx, name, date })) },
      plan: [
        work('11', '17:00', 'Расклад для Марины', 'Онлайн, час'),
        work('12', '20:00', 'Отправить трактовку', 'Работа', [sub('s4', 'Фото карт', true), sub('s5', 'Итог в три строки')]),
        work('13', '23:00', 'Подготовить алтарь', 'К полнолунию'),
      ],
      waiting: [
        card('d', '«Три карты на работу» сбылся?', 'Расклады, Марина, 21 дек', 'Сбылся', 'Ещё нет', { section: 'spr' }),
        card('e', 'Осталось 2 белые свечи, нужны завтра', 'Кладовая', 'Купить', 'Есть замена', { section: 'ainv' }),
      ],
    },
    counts: { nexus: { mem: 312, ppl: 14, inv: 86, shop: 4, notes: 23, tasks: 17, cats: 2 }, arcana: { cli: 9, spr: 3, rit: 1, gri: 42, ainv: 31, anote: 5 } },
    index: {
      nexus: [
        ['mem', 'Не любит кориандр'], ['mem', 'Отвечать списком'], ['inv', 'Паяльник', 'коробка на шкафу'], ['inv', 'Кабель USB-C, 3 шт.', 'верхний ящик стола'],
        ['shop', 'Корм котам', 'осталось на 5 дней'], ['shop', 'Молоко'], ['ppl', 'Маша'], ['ppl', 'Тимур'],
      ].map(([section, title, s = '']) => ({ section, title, sub: s, words: '' })),
      arcana: [['cli', 'Вера'], ['cli', 'Марина'], ['spr', 'Три карты на работу', 'Марина'], ['gri', 'Свойства полыни']]
        .map(([section, title, s = '']) => ({ section, title, sub: s, words: '' })),
    },
  }
}

const people = [['Маша', 'любит пионы'], ['Тимур', 'не ест рыбу'], ['Тётя Лена', 'звонить по воскресеньям']]

// Answers every /api/** request of a page. `rules` lets a scenario make a path slow or broken.
// invented things: what is to buy and what is at home
const thing = (id, name, cat, extra = {}) => ({ id, name, cat, done: false, status: 'Not started', ...extra })
const lists = {
  buy: [thing('71', 'Корм котам', '🐾 Коты', { price_plan: 900, priority: '🔴', note: 'осталось на 5 дней' }), thing('72', 'Молоко', '🍜 Продукты'),
    thing('73', 'Лампочка E14', '🏠 Дом', { source: 'хозяйственный' }), thing('74', 'Скотч', '🏠 Дом')],
  check: [],
  inv: [thing('81', 'Кабель USB-C', '💻 Техника', { qty: 3, location: 'верхний ящик стола' }), thing('82', 'Паяльник', '💻 Техника', { location: 'коробка на шкафу' }),
    thing('83', 'Пластырь', '🏥 Здоровье', { location: 'пенал у дивана' }), thing('84', 'Вакуумные пакеты', '🏠 Дом', { location: 'под кроватью' })],
}

export async function mockApi(page, data = makeData(), rules = {}, { twins = false, desk = false } = {}) {
  if (!desk) await page.addInitScript(() => localStorage.setItem('desk_no', '1'))      // the offer of notifications has its own scenarios
  // Nexus and Arcana are drawn by WebGL: without a graphics card two more canvases slow every scenario. Theirs is twins.spec.mjs
  if (!twins) await page.addInitScript(() => localStorage.setItem('twins_off', '1'))
  const calls = []
  let id = 100
  // the server's one slot for «Отменить»: the newest action replaces the older
  let undo = null
  const keep = (answer) => {
    const before = structuredClone(data)
    undo = { token: `undo-token-${++id}`, back: () => Object.assign(data, before) }
    return { ...answer, undo: undo.token }
  }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    const method = req.method()
    const body = method === 'GET' ? null : JSON.parse(req.postData() || 'null')
    if (method !== 'GET') calls.push({ method, path, body })
    const rule = Object.entries(rules).find(([k]) => `${method} ${path}`.startsWith(k))?.[1]
    if (rule?.delay) await new Promise((r) => setTimeout(r, rule.delay))
    if (rule?.status) return route.fulfill({ status: rule.status, json: { detail: 'broken on purpose' } })

    const mode = url.searchParams.get('mode') || 'nexus'
    const json = (x) => route.fulfill({ json: x })
    if (path === '/api/day') return json(data[mode])
    if (path === '/api/day/plan') return json({ date: url.searchParams.get('day'), label: 'пт, 25 дек', plan: data.leafed?.[url.searchParams.get('day')] || [] })
    if (path === '/api/week') {
      const start = url.searchParams.get('start') || data.nexus.date
      const shift = (n) => { const d = new Date(`${start}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10) }
      data.ahead ||= [{ ...data[mode].plan[0], id: '31', time: '10:00', title: 'Забрать посылку', section: 'Дорога и доставки', date: '2026-12-25' }, { ...data[mode].plan[0], id: '32', time: '', title: 'Записаться на стрижку', section: 'Ателье', date: '2026-12-28' }]
      const names = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб']
      return json({ today: data.nexus.date, start, loose: data[mode].loose || [], daily: ['Полить цветы'], past: start === data.nexus.date ? data.past || [] : [], later: data.later || [], days: Array.from({ length: 7 }, (_, i) => shift(i)).map((date) => ({ date, name: names[new Date(date).getUTCDay()], day: `${+date.slice(8)} дек`,
        items: date === data.nexus.date ? data[mode].plan : data.ahead.filter((x) => x.date === date) })) })
    }
    if (path === '/api/arcana/moon-phases') return json({ current: data.arcana.moon, upcoming: data.arcana.moon.next })
    if (path === '/api/sections') return json({ counts: data.counts[mode] })
    if (path === '/api/today/modules') return json(data.modules || { day: data.nexus.date, part: 'evening', modules: [] })
    if (path === '/api/week/modules') return json(data.weekModules ? data.weekModules(url.searchParams.get('start')) : { day: data.nexus.date, start: data.nexus.date, modules: [] })
    const move = path.match(/^\/api\/today\/modules\/([^/]+)\/move$/)
    if (move) {
      const m = data.modules.modules.find((x) => x.module === move[1])
      m.moves = { ...m.moves }
      if (body.time) m.moves[body.card] = body.time; else delete m.moves[body.card]
      return json({ ok: true, moves: m.moves })
    }
    const act = path.match(/^\/api\/today\/modules\/([^/]+)\/act$/)
    if (act) {
      const step = data.modules.modules.find((x) => x.module === act[1]).items.find((i) => i.id === body.item_id).steps.find((x) => x.id === body.step_id)
      step.done = body.action === 'done'
      return json({ ...body, done: step.done })
    }
    if (path === '/api/push/key') return json({ key: 'BA'.padEnd(87, 'A') })
    if (path.startsWith('/api/push/')) return json({ ok: true })
    const single = path.match(/^\/api\/day\/task\/(\d+)$/)
    if (single) return json({ id: single[1], source: 'task', time: '', title: 'Давнее дело', section: 'Дела', done: false, subtasks: [], cat: '', prio: '🟡', date: '', repeat: '' })
    if (path === '/api/search-index') return json({ items: data.index[mode] })
    if (path === '/api/weather') return json({ kind: 'clear', temp: -3, description: 'Ясно', city: 'Город' })
    if (path === '/api/people') return json({ total: 3, people: people.map(([name, about], i) => ({ id: i + 1, name, label: `${name} — ${about}`, aliases: [], accounts: [], status: 'confirmed', counts: { confirmed: 2 } })) })
    if (path === '/api/people/alias-disputes') return json({ total: 0, people: [] })
    // `data.broken` hands a section a shape it cannot draw: its screen throws, as a bug would
    data.notes ||= [{ id: '1', title: 'Плейлист для вечерней работы', tags: ['💡 Идея'], date: '2026-12-20' }, { id: '2', title: 'Лампа в коридор', tags: [], date: '2026-12-19' }]
    if (path === '/api/notes') return json({ notes: data.broken ? null : data.notes, tags: ['💡 Идея', '🏠 Дом', '🧠 Мысль'] })
    if (/^\/api\/notes\/\d+\/tags$/.test(path)) { data.notes.find((n) => n.id === path.split('/')[3]).tags = body.tags; return json({ ok: true, tags: body.tags }) }
    if (path === '/api/tasks' && method === 'GET') return json({ tasks: ['Поменять воду', 'Собрать статью', 'Купить лампочку', 'Полить цветы', 'Позвонить в сервис'].map((title, i) => ({ id: String(i + 1), title, cat: '🏠 Быт', prio: '🟡', deadline: '2026-12-23', status: 'active' })) })
    if (path === '/api/finance' && method === 'GET') return json({ total: 300, budget: { day: 1000, spent: 300, left: 700, pct: 30 }, items: [{ id: '1', desc: 'Проезд', cat: '🚇 Транспорт', amt: 100 }, { id: '2', desc: 'Обед', cat: '🍜 Кафе', amt: 200 }] })
    if (path === '/api/assistants/writes') {
      const a = data.assistants || { rows: [], unavailable: [], next: null }
      return json(url.searchParams.get('cursor') ? { rows: a.page2, unavailable: a.unavailable, next: null }
        : { rows: a.rows, unavailable: a.unavailable, next: a.next })
    }
    if (path === '/api/assistants/undo') {
      const a = data.assistants
      a.posts = (a.posts || 0) + 1
      if (body.keys.length > 50) return route.fulfill({ status: 422, json: { detail: 'too many' } })
      if (a.posts === a.failPost) return route.fulfill({ status: 500, json: { detail: 'broken on purpose' } })
      return json({ results: body.keys.map((key) => {
        const no = data.assistants.refuse[key]
        if (!no) Object.assign(data.assistants.rows.find((r) => r.key === key), { state: 'undone' })
        return { key, outcome: no ? 'changed' : 'undone', done: !no, message: no || 'Отменено' }
      }) })
    }
    if (path === '/api/memory/sections') return json({ me: { total: 12, pending: 0 }, people: { total: 3, pending: 0 }, cats: { total: 2 }, misc: { total: 5 } })
    if (path === '/api/memory' && method === 'GET') return json(data.memory || { items: [], categories: [] })
    if (path === '/api/cats' && method === 'GET') return json({ total: 0, cats: [], general_count: 0, care: null })
    if (path === '/api/lists/sitter-preview') return json({ count: 1, lists: [{ name: 'Для ситтера', items: [{ name: 'Тестовый корм' }] }], inventory_count: 0, inventory: [] })
    if (path === '/api/shell/atelier/things') return json(data.things || { available: true, generated_at: null, items: [] })
    if (path === '/api/shell/atelier/to-buy') return json(data.toBuy || { available: true, generated_at: null, items: [] })
    if (path === '/api/shell/atelier/bought') { data.kept = data.toBuy; data.toBuy = { ...data.toBuy, items: data.toBuy.items.filter((x) => x.id !== `atelier-${body.item_id}`) }; return json({ ok: true, undo_id: 5 }) }
    if (path === '/api/shell/cats/to-buy') return json(data.catsToBuy || { available: true, generated_at: null, items: [] })
    if (path === '/api/shell/cats/bought') { data.catsKept = data.catsToBuy; data.catsToBuy = { ...data.catsToBuy, items: data.catsToBuy.items.filter((x) => x.id !== `cats-${body.item_id}`) }; return json({ ok: true, undo_id: 7 }) }
    if (path === '/api/shell/cats/bought/undo') { data.catsToBuy = data.catsKept; return json({ outcome: 'undone' }) }
    if (path === '/api/shell/atelier/bought/undo') { data.toBuy = data.kept; return json({ outcome: 'undone' }) }
    if (path === '/api/lists') {
      const type = url.searchParams.get('type')
      return json({ type, items: (data.lists?.[type] || lists[type] || lists.buy).map((x) => ({ ...x })), summary: {} })
    }
    const item = path.match(/^\/api\/lists\/([^/]+)(\/checkout)?$/)
    if (item && (method === 'PATCH' || item[2])) {
      data.lists ||= structuredClone(lists)
      const before = keep({ ok: true })
      for (const x of Object.values(data.lists).flat()) {
        if (x.id !== item[1]) continue
        // as the server does: an expense only for a thing not yet bought
        if (item[2] && !x.done && body.price) (data.spent ||= []).push({ id: x.id, amount: body.price })
        if (item[2]) x.done = true
        else Object.assign(x, body)
      }
      return json(before)
    }

    if (path === '/api/undo') {
      if (!undo || body.token !== undo.token) return route.fulfill({ status: 409, json: {} })
      undo.back()
      return json({ ok: true })
    }

    let m = path.match(/^\/api\/(tasks|arcana\/works)\/([^/]+)\/(done|reopen)$/)
    if (m && method === 'POST') {
      const answer = keep({ ok: true })
      for (const mode2 of ['nexus', 'arcana']) {
        const item = data[mode2].plan.find((x) => x.id === m[2])
        if (item) item.done = m[3] === 'done'
      }
      if (m[3] === 'done') data.nexus.streak = { current: 18, today: true }
      return json(answer)
    }
    m = path.match(/^\/api\/lists\/([^/]+)\/done$/)
    if (m) {
      for (const x of [...data.nexus.plan, ...data.arcana.plan]) for (const s of x.subtasks) if (s.id === m[1]) s.done = true
      return json({ ok: true })
    }
    m = path.match(/^\/api\/answer\/(.+)$/)
    if (m) {
      for (const mode2 of ['nexus', 'arcana']) data[mode2].waiting = data[mode2].waiting.filter((c) => c.key !== m[1])
      return json({ ok: true })
    }
    if (path === '/api/tasks' && method === 'POST') {
      const [date, time = ''] = String(body.date).split('T')
      const task = { id: String(++id), source: 'task', time: time.slice(0, 5), title: body.title, section: 'Дела', done: false, subtasks: [], cat: '', prio: '🟡', date, repeat: '', dur: body.duration_min || 0 }
      if (date !== data.nexus.date) data.ahead?.push(task)
      if (date === data.nexus.date) data.nexus.plan = [...data.nexus.plan, task].sort((a, b) => (a.time || '99').localeCompare(b.time || '99'))
      return json({ ok: true, id: task.id })
    }
    const point = path.match(/^\/api\/(tasks|arcana\/works)\/([^/]+)\/subtasks$/)
    if (point) {
      const row = { id: `p${++id}`, title: body.title, done: false }
      for (const x of [...data.nexus.plan, ...data.arcana.plan]) if (x.id === point[2]) x.subtasks = [...(x.subtasks || []), row]
      return json({ ok: true, ...row })
    }
    const gone = path.match(/^\/api\/(tasks|arcana\/works)\/([^/]+)\/cancel$/)
    if (gone) {
      const answer = keep({ ok: true })
      for (const d of [data.nexus, data.arcana]) d.plan = d.plan.filter((x) => x.id !== gone[2])
      return json(answer)
    }
    if (path === '/api/arcana/works' && method === 'POST') {
      data.arcana.plan = [...data.arcana.plan, { id: String(++id), source: 'work', time: body.deadline_time || '', title: body.title, section: 'Работа', done: false, subtasks: [], cat: '', prio: '', date: body.date, repeat: '', dur: body.duration_min || 0 }]
      return json({ ok: true, id: String(id) })
    }
    const long = path.match(/^\/api\/arcana\/works\/([^/]+)\/duration$/)
    if (long) {
      for (const x of data.arcana.plan) if (x.id === long[1]) x.dur = body.duration_min
      return json({ ok: true })
    }
    if (path === '/api/arcana/sessions') return json({ sessions: [['Три карты на работу', 'Марина'], ['Расклад на месяц', 'Личный'], ['Да или нет', 'Олег']].map(([title, client], i) => ({ slug: `s${i}`, id: String(i), ru_title: title, client, first_date: '2026-12-21', status: 'wait' })) })
    m = path.match(/^\/api\/(tasks|arcana\/works)\/([^/]+)\/edit$/)
    if (m && method === 'POST') {
      const answer = keep({ ok: true })
      const side = data[m[1] === 'tasks' ? 'nexus' : 'arcana']
      const known = [...(data.ahead || []), ...side.plan, ...(side.loose || [])].find((x) => x.id === m[2])
      if (data.ahead && known && body.date) {            // the week: it stands on its new day only
        data.ahead = data.ahead.filter((x) => x.id !== m[2]); side.plan = side.plan.filter((x) => x.id !== m[2])
        if (side.loose) side.loose = side.loose.filter((x) => x.id !== m[2])
        ;(body.date === side.date ? side.plan : data.ahead).push({ ...known, date: body.date, time: body.deadline_time || known.time })
        return json(answer)
      }
      for (const x of data.ahead || []) if (x.id === m[2]) { if (body.explicit_duration) x.dur = body.duration_min || 0; if (body.no_time) x.time = '' }
      const own = data[m[1] === 'tasks' ? 'nexus' : 'arcana']
      const lists = [own.undated, own.loose].map((l) => l || [])
      const taken = body.date && (own !== data.nexus || body.date === own.date) && lists.flat().find((x) => x.id === m[2])
      if (taken) {
        for (const k of ['undated', 'loose']) if (own[k]) own[k] = own[k].filter((x) => x.id !== m[2])
        own.plan = [...own.plan, { ...taken, date: body.date, time: '', done: false, subtasks: [] }]
      }
      for (const x of [...data.nexus.plan, ...data.arcana.plan]) {
        if (x.id !== m[2]) continue
        if (body.deadline_time) x.time = body.deadline_time
        if (body.title) x.title = body.title
        if (body.explicit_duration) x.dur = body.duration_min || 0
        if (body.prio) x.prio = body.prio
        if (body.cat) x.cat = body.cat
      }
      if (body.date && body.date !== data.nexus.date) data.nexus.plan = data.nexus.plan.filter((x) => x.id !== m[2])
      return json(answer)
    }
    if (path === '/api/categories') return json({ categories: url.searchParams.get('type') === 'work' ? ['🃏 Расклад', '✨ Ритуал'] : ['🏠 Быт', '🐾 Коты', '💼 Работа', '🏥 Здоровье', '👥 Люди', '💳 Прочее'], front: url.searchParams.get('type') === 'task' ? ['💼 Работа', '🏠 Быт', '🏥 Здоровье'] : undefined })
    return method === 'GET' ? route.fulfill({ status: 404, json: {} }) : json({ ok: true })
  })
  await page.route(/telegram\.org/, (r) => r.fulfill({ body: '', contentType: 'application/javascript' }))
  await page.addInitScript(() => sessionStorage.setItem('hl_login_attempt', '1'))
  return { calls, data }
}
