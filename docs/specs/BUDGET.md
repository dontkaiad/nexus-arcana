# BUDGET — data-model contract (бюджет / day limit)

Code conforms to: 5a57b8c (+ this change: _calc_free_remaining formula). (+ #144: user_notion_id → user_id; + #6: debt free-text path via `parse_and_store`; + #136: debt-name morphology match; + #44: goal create/edit/close from the Mini App; + #123: debt 4-direction form + close from the Mini App, `they_owe` list; + #205: goals move from `цель_*` Memory facts to the `goals` table, `saved` tracking + `goal/contribute`; + #208: `handle_finance_clarification` deleted; clarify / debt-overpaid / custom-limit / windfall-manual pending moved to `core.pending_kv`; windfall auto-distribution wired live via `core/classifier.py` → `finance.handle_windfall_income`.) (+ #259: 9 discretionary limits collapsed to 2 — 🏠 Бюджет на жизнь (aggregate) + 🚬 Привычки (weekly, the only one with real enforcement); overflow goes straight to cushion, no more separate 🎲 Импульсивные buffer.) This spec describes the budget data model as of
that commit; update it in the same PR that changes the model.

> Contract, not snapshot. Describes the derived model and the guarantees of
> each operation. Enumerations point at the owning code constant rather than
> restating it.

> **Отступление от конвенции specs (English-only):** раздел «Человеческая
> шпаргалка» ниже — по-русски, простыми словами, специально для Кай (СДВГ,
> явный запрос — спека должна быть понятна человеку, не только Claude-сессии
> в будущем). Технический контракт (Schema/Operations/Invariants и далее) —
> как обычно, на английском.

## Человеческая шпаргалка (для Кай)

### Четыре вида фактов — и в чём разница

1. **Постоянные** (ключ `постоянно_`; старое слово «обязательные» тоже
   работает — оставлено для привычки).
   Расход, который повторяется КАЖДЫЙ месяц: квартира, коммуналка,
   подписки, коты. Пишешь **один раз** — «постоянный расход квартира
   25000» — и он живёт вечно, повторять каждый месяц не нужно.
   Убрать: «убери постоянный расход интернет». Изменить: «измени
   постоянный квартира на 26000».

2. **Разовые** (триггер-слово «разовый»/«разовые»).
   Трата обязательна в ЭТОМ месяце, но НЕ повторится — билет, справка,
   доверенность, налог. **Обязательно пиши явно словом «разовый»**:
   «разовый расход билет 15000» (одна позиция) или «разовые: доверенность
   3500, налоги 8500» (несколько сразу через запятую/перенос строки). Без
   этого слова фраза уедет в обычную классификацию текста и может попасть
   не туда (обычная трата или постоянная память — как решит Haiku).
   Разовая трата НЕ становится фактом Памяти — это обычная запись в
   финансах (💸 Расход). В следующем периоде она никак не всплывает и
   пересчитывать бюджет из-за нее не нужно.
   Это работает и **внутри composite-дампа /budget**: если в одном
   сообщении настройки пометить строки «разовый: билет 15000» — Sonnet
   кладёт их в отдельный массив `one_time` (не в `fixed`). Такие строки
   **НЕ создают finance-транзакцию** — ни при показе плана, ни при «✅ Принять».
   Они участвуют **только в арифметике текущего расчёта**: входят в
   `one_time_total` → `already_spent` и уменьшают распределяемые в этом
   плане.

   **📦 Разовые — это обычная категория лимита** (как 🍜 Продукты). При «✅ Принять»:
   каждая позиция сохраняется в Память индивидуально (ключ `разовый_<имя>`,
   факт `разовое: <имя> — <сумма>₽`) — не для диалога, а чтобы сопоставлять
   текст будущих трат; плюс факт-лимит `лимит_разовые` = сумма всех разовых
   этого дампа. Дальше в течение месяца, когда Кай пишет трату («коммуналка
   бор 8к»), classify() сверяет описание с известными позициями и, если
   похоже, ставит `category='📦 Разовые'` — трата списывается с `лимит_разовые`
   тем же механизмом, что 🍜 Продукты. Повторная трата по той же позиции —
   снова `📦 Разовые` (пооперационно «оплачено/не оплачено» не отслеживается,
   только общий остаток категории). Перерасход → в 🎲 Импульсивные, как у
   любого лимита.

   Постоянные расходы — та же схема, категория **🔒 Фикс**, факт-лимит
   `лимит_фикс` (постоянные и так хранятся индивидуально как `постоянно_*`).

   ⚠️ Ранее проектировалось отдельное понятие «разовый долг» (таблица `debts`,
   диалог «ещё будут платежи?», компенсация превышения из подушки) —
   **отменено** как избыточное. Простая категория лимита решает ту же задачу.
   (История фиксов: до 2026-09-02 помеченные разовыми строки уходили в
   `fixed` → `постоянно_*` навсегда; до 2026-09-03 при «Принять» писались в
   Финансы, что давало двойной счёт.)

3. **Доход** — тут ДВЕ разные вещи с похожим названием, легко спутать:
   - **План дохода** (ключ `income_`) — «бюджет 100000 рублей» / «у меня
     100к в месяц» / «мой доход 90000». Как и «Постоянные» — задаётся
     один раз и живёт вечно, используется как база расчёта КАЖДЫЙ период.
   - **Разовое поступление** («доход 50к нал», «получила зарплату») — это
     обычная финансовая запись (как расход, только со знаком «+»). Она
     **не меняет** план и не запоминается на будущее — это просто факт
     «эти деньги реально пришли в этом периоде». Учитывается Sonnet
     ТОЛЬКО если плана дохода вообще нет (fallback).

4. **Долги** — отдельно от Памяти, своя таблица (`debts`), НЕ финансовая
   транзакция (заёмные деньги не считаются доходом). 4 направления
   (`direction` в форме Mini App, #123): «заняла» / «вернула долг» (`kind=i_owe`)
   и «дала в долг» / «мне вернули» (`kind=they_owe`). В бюджет входит только
   `i_owe` active; «мне должны» — актив, отдельный список. Входные пути:
   - прямая команда — «новый долг Нюша 10к до июня», «закрыла долг Х»,
     «отдала Х 5к» (только `i_owe`);
   - или диалог внутри /budget — если в тексте настройки нашлось 2+ долга
     без стратегии, бот спросит «как планируешь отдавать?» (один долг —
     стратегия считается сама: сумма / месяцы до дедлайна);
   - Mini App — форма долга с тумблером направления + погашение/закрытие
     на карточке долга.
   Платёж/стратегия задаётся один раз, дальше используется автоматически.
   В расчёт месяца попадает только ПЕРВЫЙ по дедлайну долг с платежом —
   остальные ждут своей очереди.
   Имя долга матчится сначала точным сравнением в нижнем регистре, затем —
   fallback по падежному стеммеру (`core/ru_morph.py:strip_case_ending`,
   `PgDebtsRepo._find_row_sync`): «долг Ивану» ↔ «вернула Ивана». Фаззи-матча
   по опечаткам нет — для денег рискованно, только морфология (#136).

5. **Цели** (#205) — своя таблица `goals`, не факт Памяти. Название, сумма
   (`target`), ежемесячный взнос (`monthly` — влияет на дневной лимит),
   накопленное (`saved`), статус (`active` / `achieved` / `dropped`).
   Команды: «новая цель ноутбук 200к», «убери цель ноутбук», «достигла цель
   телефон». Из Mini App: создание/правка/переименование, взнос в накопление
   (`goal/contribute`), закрытие. Накопили `target` → авто-`achieved`.

6. **Подушка** — тоже отдельная таблица `cushion`, НЕ цель. Растущий буфер
   без конца, пополняется динамически (20% дохода в комфортный месяц /
   остаток факта в тяжёлый) + вручную. Полностью описана в `CUSHION.md`.

### Кто что считает

Арифметику плана (лимиты по категориям, взнос в подушку, выбор первого
горящего долга) считает **детерминированный Python** — `compute_limits()` в
`core/budget.py`. Sonnet в `/budget` работает в две фазы: разбирает свободный
текст в структуру (Фаза 1) и пишет текстовые пояснения вокруг уже готовых
цифр (Фаза 2). Ни одной суммы лимита модель не выдаёт. Обоснование —
`docs/CASES/0022`.

### Что пересчитывается само, а что нет

- Новый доход / новая постоянная / новый разовый расход **сами по себе
  НЕ пересчитывают** уже принятый план. Принятый план — это «замороженные»
  числа (факты `лимит_*`), а не формула, которая обновляется на лету.
- Чтобы бюджет учёл новые данные — нужно явно `/budget` → «🔄 Пересчитать»
  → (если тяжёлый месяц — выбрать вариант) → «✅ Принять». Только после
  «Принять» новые лимиты/долги/цели снова записываются как факты.
- Пока не нажала «Принять» — план существует только в текущей сессии
  (не в Памяти), можно свободно «✏️ Изменить данные» или пересчитать заново.

### Незапланированный доход — что происходит (#208)

Логируешь доход, который **не** Зарплата / Практика / Жильё-аренда
(«подарок 5000», «вернули за телефон 8000») — `core/classifier.py:process_item`
пишет транзакцию `💰 Доход` в Финансы и зовёт
`finance.handle_windfall_income`:

- **Мелкий (< 50 000₽)** — распределяется **тихо**, приходит отчёт:
  - **тяжёлый месяц** (`free_after_debts < BUDGET_TIGHT_THRESHOLD`) → сначала
    докидывает 🎲 Импульсивные, с потолком `_IMPULSE_WINDFALL_CAP = 3000₽`
    за платёжный период (счётчик `impulse_windfall_бонус_<период>` в Памяти,
    скрыт из Mini App);
  - остаток (или весь доход в обычный месяц) → первый **горящий долг**
    (`monthly_payment > 0`), переплата сверх долга → 🛡️ подушка;
    нет горящего долга → всё в подушку.
- **Крупный (≥ 50 000₽)** — `_send_windfall_manual_prompt`: предпросмотр
  авто-разбивки + 4 кнопки:
  1. 🛡️ **Вся сумма в подушку**
  2. 📋 **Закрыть долги полностью** — гасит долги по очереди, остаток → подушка
  3. ⚖️ **Разделить** — пишешь текстом «60000 в подушку, 40000 на цель телефон»
     (ловит `handle_windfall_split_text`; сумма меньше дохода → остаток в подушку;
     цель не нашлась → её доля в подушку)
  4. ✅ **Оставить как предложено** — применяет авто-разбивку из предпросмотра

Всё это **не** трогает принятый план `/budget` (лимиты по категориям).
Одноразовый подарок — это движение денег между подушкой / долгом /
импульсивным лимитом, а не новый `income_`-факт. Хочешь учесть его в плане —
запусти `/budget` → «🔄 Пересчитать» руками.

pending крупной суммы между предпросмотром и кнопкой — в `core.pending_kv`
(`_PK_WINDFALL`, TTL 30 мин), переживает рестарт.

### Полный цикл /budget

> **Железный принцип: планирование пишет только в Память и служебные таблицы
> (`debts`, `goals`, `cushion`). В Финансы планирование не пишет никогда.** Транзакцию
> в Финансах создаёт только Кай, вручную, по факту траты или поступления.

1. `/budget` — если данных ещё вообще нет (ни постоянных, ни лимитов) →
   бот просит написать всё одним сообщением (доход, постоянные, долги,
   цели), + отдельно напоминает про «разовый расход». Если данные уже
   есть — сразу показывает **сохранённый** план (без Sonnet, бесплатно).
2. Если в тексте 2+ долга без стратегии — бот спрашивает «как планируешь
   отдавать?» (свободный текст). Один долг — стратегия сама (сумма /
   месяцы до дедлайна).
3. Python считает план (`_apply_computed_limits` → `compute_limits`):
   - комфортный месяц (`free_after_debts ≥ 25 500₽`, т.е. остаток **после
     железных** транспорт+импульс ≥ 23 000₽ — единый порог
     `core.budget.BUDGET_TIGHT_THRESHOLD = _PRIORITY_FLOOR + IRON_TOTAL`) —
     один план;
   - тяжёлый месяц (`< 25 500₽`) **И есть реальный платёж по долгу в этом
     периоде** (`total_debt_payment > 0`) — два варианта: **А** «Платить
     по плану» (жёстко, с железными минимумами на еду/транспорт/импульсивные)
     и **Б** «Пересмотреть стратегию» (мягче, но платёж по долгу меньше);
   - тяжёлый месяц, **но платежа по долгу нет** (`total_debt_payment == 0`,
     все долги отложены/на паузе) — **один план** (`is_tight_month: false`,
     без А/Б). Варианту Б нечего уменьшать → развилку не показываем.
4. Если был выбор А/Б — жмёшь кнопку, план обновляется под выбранный вариант.
5. «✅ Принять» — план сохраняется: лимиты (`лимит_*` факты Памяти,
   ручные `[ручной]` не трогаются), постоянные из `plan["fixed"]` (`постоянно_*`
   факты), доход (`income_` факт), цели (в таблицу `goals`, #205), долги
   (в таблицу `debts` со стратегией/платежом). Подушка — своя таблица
   (`cushion`, см. `CUSHION.md`). Взнос плана в подушку (`cushion_contribution`)
   записывается в `cushion.planned_contribution` и кредитуется в баланс
   один раз на переходе периода.
   Позиции из `plan["one_time"]` — в Финансы **не** пишутся (принцип выше),
   но сохраняются в Память индивидуально (`разовый_<имя>`, факт
   `разовое: <имя> — N₽`) для сопоставления будущих трат; старые `разовый_*`,
   которых нет в новом списке, деактивируются (как `постоянно_*`).
   Плюс два факта-лимита с прямой суммой позиций: `лимит_фикс` = `fixed_total`
   (🔒 Фикс), `лимит_разовые` = `one_time_total` (📦 Разовые). Апсерт по ключу —
   каждый период разовые свои. Эти две категории **не** в `_BUDGET_VARIABLE_CATS`
   и **не** участвуют в `compute_limits`/приоритетном дележе — параллельные
   счётчики. В цикле `fixed` стоит sanity-`warning`, если туда всё же попадёт
   что-то со словом «разов» в названии.
6. Пока план не принят: «📋 Стратегия долгов» — переспросить стратегию,
   «✏️ Изменить данные» — свободным текстом сказать что поправить и
   пересчитать, «❌ Закрыть план» — выйти из режима настройки совсем.

### already_spent и экономия с прошлого периода

- **already_spent** — сумма ВСЕХ трат текущего периода (не только
  разовых — любая обычная финансовая запись, включая обычные «потратила
  X на Y») **плюс `one_time_total`** — разовые, помеченные прямо в
  composite-дампе /budget (они **никогда не становятся** finance-транзакцией
  через планирование — деньги просто считаются потраченными в этом расчёте).
  При пересчёте плана
  Sonnet сначала вычитает объединённый `already_spent` из «Распределяемых»
  — уже потраченное не считается ещё раз. В начале нового периода (после
  дня зарплаты) финансовая часть сама обнуляется — период для подсчёта
  сдвигается.
  В выводе плана: только разовые (реальных прошлых трат нет) → одна строка
  «📤 Разовые в этом периоде: X₽»; есть и реальные траты, и разовые из
  дампа → две строки — «📤 Уже потрачено (реальные траты): A₽» и
  «📤 Разовые из этого плана: B₽» (A = `already_spent − one_time_total`).
- **savings_from_last_period** — если в закончившемся периоде остались
  неизрасходованные деньги по лимитам, при переходе на новый период
  (день зарплаты) бот присылает обзор и держит эту сумму в памяти сессии
  до следующего пересчёта; при пересчёте плана она **прибавляется** к
  «Распределяемым» — сэкономленное реально уходит в план, а не просто
  упоминается фразой в тексте.
- Оба механизма считаются **один раз**, в общей `_period_spending()`
  (`nexus/handlers/finance.py`), и пробрасываются в **оба** промпта —
  полный (`BUDGET_SONNET_SYSTEM`, Шаг 1.5/1.6) и legacy (первый `/budget`
  с нуля, `_BUDGET_PARSE_PROMPT_LEGACY`, шаг 3). Одно место расчёта
  специально, чтобы не разъезжались как порог 18500/15500 ниже.

### #259 (2026-09-14): 9 лимитов → 2 (Бюджет на жизнь + Привычки)

Девять отдельных дискреционных лимитов ощущались как постоянное давление
("контроль ради контроля"), при этом реально важно отслеживать только
**Привычки** (то, от чего Кай хочет отходить) — остальное просто нужно
**видеть** (обычная разбивка трат по категориям), без отдельного потолка на
каждую. Договорённость с Кай: траты по-прежнему логируются в те же 9
категорий (`_BUDGET_VARIABLE_CATS`, разбивка по месяцу видна как раньше) —
меняется только то, что СЧИТАЕТСЯ лимитом/перерасходом.

`core/budget.py:compute_limits()` **сама не изменилась** — все константы,
арифметика, `_distribute_limits`, комфортный/тяжёлый месяц — как в разделе
ниже. Агрегация — отдельный чистый шаг **над** её результатом:

- `core.budget.CAT_LIFE = "🏠 Бюджет на жизнь"`,
  `LIFE_BUDGET_CATEGORIES = LIMIT_CATEGORIES минус CAT_HABITS`.
- `core.budget.split_life_and_habits(limits)` → `{CAT_LIFE: сумма всех кроме
  Привычек, CAT_HABITS: Привычки без изменений}`.
- `nexus/handlers/finance.py:_limits_fields()` зовёт эту функцию и ДОПОЛНИТЕЛЬНО
  делит Привычки на `_HABITS_WEEKLY_DIVISOR` (4, "недель в месяце" —
  грубое допущение, не точный подсчёт календарных недель периода) — Привычки
  хранятся и проверяются как **недельный**, а не месячный лимит.
- Раньше отдельная строка `impulse_budget` (🎲 Импульсивный — резерв на
  превышения) — теперь всегда `0`: слит в `CAT_LIFE`. Все три места, что её
  показывали/сохраняли (`_format_plan` ×2, `_save_budget_plan`), уже были
  написаны как `if impulse: ...` — с `impulse=0` эти ветки просто не
  выполняются, никакой отдельной правки не понадобилось.
- На Accept пишутся **два** факта-лимита вместо девяти:
  `лимит_бюджет на жизнь` (месяц) и `лимит_привычки` (**неделя**, не месяц —
  единственный лимит с реальным enforcement). Формат факта тот же
  (`лимит: <cat> — N₽/мес` / `.../неделю`), `get_limits()`/`LIMIT_AMOUNT_RE`
  не изменились — читают по тому же regex независимо от подписи периода.

**`_check_budget_limit` (реактивный чек после траты, #259):**
- Категория `🚬 Привычки` → окно **календарная неделя** (понедельник 00:00
  по личному tz, `core.budget.calendar_week_start_iso`, НЕ платёжный
  период) — перерасход виден быстрее, не только под конец месяца.
- Категория ∈ `LIFE_BUDGET_CATEGORIES` (Продукты/Транспорт/Кафе/Бьюти/
  Здоровье/Гардероб/Хобби/Импульсивные) → сумма трат по **ВСЕМ** этим
  категориям сразу за платёжный период, сверяется с `лимит_бюджет на жизнь`.
  Одна купленная категория может утопить лимит из-за трат в других — это
  осознанно (весь смысл в том, что это ОДИН бюджет на всё).
- **Ручной лимит на одну конкретную категорию побеждает агрегат.** Если
  Кай позже поставит `лимит кафе 5000` (`_LIMIT_OVERRIDE_RE`, как раньше),
  `_check_budget_limit` находит именно этот факт (substring-матч, исключая
  сам агрегатный ключ) и проверяет Кафе отдельно, весь платёжный период —
  старое поведение сохранено для любой вручную заданной категории.
- **Перерасход** (любого из трёх случаев — Привычки/агрегат/ручной лимит на
  категорию) списывается **прямо из подушки** (`cushion.add_to_balance`,
  отрицательным инкрементом, с уведомлением о новом балансе). Раньше (#258)
  overflow сначала съедал остаток отдельного лимита 🎲 Импульсивные — этот
  промежуточный шаг убран вместе с самой категорией (`_calc_impulse_status`
  / `_handle_impulse_overflow` удалены, больше не существуют).

**Mini App display (`miniapp/backend/routes/finance.py`, #259):**
- `_view_month()` — строка «Привычки» в разбивке по категориям месяца
  показывается БЕЗ `limit`/`pct` (`limit = None`): сравнивать недельный лимит
  Привычек с месячной суммой трат дало бы бессмысленно раздутый процент.
  Корректный (по календарной неделе) расчёт живёт отдельно в `_view_limits()`.
- `_view_limits()` — делает ДВА запроса вместо одного: за платёжный период
  (для агрегата `CAT_LIFE`, суммирует траты по всем `LIFE_BUDGET_CATEGORIES`
  в один синтетический `spent_by_link[cat_link(CAT_LIFE)]`, т.к. ни одна
  реальная трата не имеет категорию-агрегат) и отдельно за календарную
  неделю (`calendar_week_start_iso`) только для Привычек. `LIMIT_DISPLAY`
  (core/budget.py) содержит `"бюджет на жизнь": "🏠 Бюджет на жизнь"` —
  без этой записи `display_limit_name()` возвращает сырой ключ факта вместо
  человекочитаемого названия, и агрегатная строка не попадает в ответ API.

**`discretionary_free()` (core/budget.py, «Свободно» в Mini App/боте):**
Привычки исключены из суммы (и из лимита, и из факта потраченного) —
недельная цифра не имеет смысла внутри величины за весь платёжный период
(месячные траты на привычки почти всегда «съели» бы недельный лимит,
обнуляя «Свободно» без всякой связи с реальным перерасходом). У Привычек
свой отдельный еженедельный сигнал (`_check_budget_limit`), не эта карточка.

**Что не тронуто:** Фикс/Разовые (свои факты, `is_parallel_limit`, весь
платёжный период) — без изменений. `_BUDGET_VARIABLE_CATS` (категории,
которые Sonnet может присвоить трате) — без изменений, 8 категорий по-прежнему
живые для классификации. Windfall-распределение (`handle_windfall_income`,
раздел «Незапланированный доход» выше) читало `лимит_импульсивные` для
топ-апа в тяжёлый месяц (`_IMPULSE_WINDFALL_CAP`) — с #259 такого факта
больше нет, `current_impulse` в `_distribute_windfall_income` всегда `0`,
шаг "докинуть в импульсивный" тихо пропускается (деньги идут сразу в
долг/подушку, как при отсутствующем импульсивном резерве раньше) — это
осознанно принятое упрощение, не полноценно адаптированная логика.

### Как Python распределяет лимиты по категориям

Считает **только** `core/budget.py:compute_limits()` (Sonnet цифры лимитов
не выдаёт). Все числа — именованные константы в начале `core/budget.py`,
менять там. Логика одна для комфортного месяца и для варианта А/Б тяжёлого
(#259: этот расчёт НЕ изменился — агрегация в 2 категории идёт поверх его
результата, см. предыдущий раздел):

1. `discretionary = distributable_pool − total_debt_payment` (это
   `free_after_debts`).
2. **Железные категории** снимаются первыми: 🚕 Транспорт `IRON_TRANSPORT`
   (1 500) + 🎲 Импульсивные `IRON_IMPULSE` (1 000) = `IRON_TOTAL` 2 500₽.
   🍜 Продукты и 🚬 Привычки в железные **не входят**. 💅 Бьюти — тоже нет
   (маникюр перестал быть фиксом). Если `discretionary < IRON_TOTAL` —
   транспорт и импульсивные режутся пропорционально, остальное 0.
3. `pool_after_iron = discretionary − IRON_TOTAL`.
4. **Комфортный месяц** (`pool_after_iron ≥ _PRIORITY_FLOOR`, 23 000):
   - в подушку резервируется `CUSHION_COMFORTABLE_RATE` (20%) от
     `income_total` **до** раздачи лимитов — лимиты считаются от
     уменьшенного пула;
   - 🍜 Продукты = `PRODUCTS_TARGET` (10 000) плоско;
   - 🚬 Привычки = `min(HABITS_CEILING 13 000, остаток пула − продукты)`;
   - остаток после продуктов и привычек — по **фиксированному приоритету**
     `PRIORITY_CHAIN`, каждая категория забирает 50% оставшегося, последняя
     в цепочке — весь хвост (округление не теряется). Не хватило → младшие
     = 0, это ожидаемо:
     1. 🍱 Кафе/Доставка
     2. 💅 Бьюти
     3. 🏥 Здоровье
     4. 👗 Гардероб
     5. 📚 Хобби/Учеба
5. **Тяжёлый месяц** (`pool_after_iron < _PRIORITY_FLOOR`): подушка 0₽,
   `pool_after_iron` делится **пополам** между 🍜 Продуктами и 🚬 Привычками,
   `PRIORITY_CHAIN` вся по нулям.

🐾 Коты и 🏠 Жильё/подписки — это `постоянные`/фикс, не переменные лимиты,
в этом дележе не участвуют.

### Шпаргалка команд

| Действие | Что писать |
|---|---|
| Добавить постоянный расход | «постоянный расход [что] [сумма]» (или «обязательный расход») |
| Убрать постоянный расход | «убери постоянный расход [что]» |
| Изменить постоянный расход | «измени постоянный [что] на [сумма]» |
| Разовая трата этого месяца | «разовый расход [что] [сумма]» или «разовые: [что] [сумма], [что] [сумма]» |
| Задать/изменить план дохода | «бюджет [сумма] рублей» / «у меня [сумма]к в месяц» |
| Разовое поступление денег (без изменения плана) | «доход [сумма] [нал/карта]» |
| Новый долг | «новый долг [имя] [сумма] до [месяц]» |
| Закрыть долг | «закрыла долг [имя]» |
| Частичная выплата долга | «отдала [имя] [сумма]» |
| Ручной лимит по категории | «лимит [категория] [сумма]» |
| Новая цель | «цель [что] [сумма]» |
| Показать план | `/budget` |
| Пересчитать с учётом новых данных | кнопка «🔄 Пересчитать» под /budget |
| Зафиксировать пересчитанный план | кнопка «✅ Принять» |

### ⚠️ Известные нестыковки в коде (зафиксировано как есть, не додумано)

- ~~Железные минимумы (продукты/транспорт/импульсивные) в промпте Sonnet
  суммируются в 15 500₽, но два UI-порога «показать ⚠️ жёстко» сравнивали
  со старым 18 500₽~~ — синхронизировано, оба места (`_run_budget_analysis`,
  `_format_plan`) теперь сравнивают с `15500`.
- ~~already_spent/savings_from_last_period реализованы только в «полном»
  промпте, не в legacy-промпте первого запуска~~ — синхронизировано,
  оба промпта получают эти значения через общий `_period_spending()`.
- ~~При «✅ Принять» позиции `plan["one_time"]` писались в Финансы как
  💸-транзакции — планирование не должно писать в Финансы, и это давало
  двойной счёт при пересчёте после Принятия~~ — **исправлено** (2026-09-03):
  `_save_budget_plan` больше не трогает Финансы, `one_time` живёт только в
  арифметике расчёта.
- ~~Порог «тяжёлого месяца» жил тремя разными числами: `is_tight` в
  `_apply_computed_limits` сравнивал `free_after` с `30000`, плашка «жёстко»
  и лейбл варианта А — с `25500`, а `compute_limits` — с `_PRIORITY_FLOOR`
  (23000) на `pool_after_iron`~~ — **исправлено** (2026-09-03): одна константа
  `core.budget.BUDGET_TIGHT_THRESHOLD = _PRIORITY_FLOOR + IRON_TOTAL` (25500,
  измеряется на `free_after_debts`), импортируется в `finance.py` в оба места.
  Развилка А/Б теперь включается ровно тогда, когда `compute_limits` считает
  месяц не комфортным.
- «Доход» как название путает две разные сущности: план дохода (`income_`,
  Памяти-факт, персистентный) и разовое поступление денег (обычная
  finance-транзакция типа «Доход», не персистентная). Если решишь это
  переименовать так же, как «обязательные → постоянные» — заводи отдельную
  задачу, здесь только зафиксировано наблюдение.
- ~~Windfall-модуль в `finance.py` мёртв в проде — вызывается только из
  test-only `handle_finance_text`~~ — **подключён** (#208): точка входа
  `finance.handle_windfall_income` зовётся из `core/classifier.py` на любом
  income-событии кроме ЗП/практики/жилья (см. «Незапланированный доход —
  что происходит» выше). Заменил прежнее «📊 Пересчитать бюджет?».
- ~~`handle_finance_clarification` (`@router.message(F.text)`, перебивался
  `handle_text` на уровне dp); `handle_finance_text`, `finance._pending_finance`
  и callbacks `fin_expense`/`fin_income`/`fin_barter`/`fin_save_asis`/`fin_cancel`
  — все мёртвы~~ — **удалены** (#208). Живой clarify доход/расход —
  `nexus_bot.on_finance_clarify` (`fin_type_*`), pending на `core.pending_kv`.
- ~~Утечка полного списка категорий (19 шт., с 🔮 Практика / 🕯️ Расходники
  Арканы, 💰 Зарплата, 💼 Фриланс) в бюджетные промпты; `_BUDGET_VARIABLE_CATS`
  — мёртвая константа~~ — **исправлено**. Оба промпта теперь получают
  ТОЛЬКО `_BUDGET_VARIABLE_CATS` (8) как категории для лимитов: legacy —
  плейсхолдер `{budget_limit_categories}` (`{finance_categories}` убран),
  Sonnet — поле `"budget_limit_categories"` в контекст-JSON
  (`_build_sonnet_input`, `"finance_categories"` убрано). В `ОГРАНИЧЕНИЯ`
  обоих промптов — «категории для limits ТОЛЬКО из этого списка».
  `_BUDGET_VARIABLE_CATS` совпадает с 3 якорными + 5 приоритетного дележа.

---

## Purpose

Budget is a **derived planning view**. It is computed on demand from the
plan lines (the `budget_lines` table, see "Storage of the plan" below)
plus active debts (the `debts` table). `core/budget.py` is the shared layer
behind the Nexus `/budget` command and the Mini App finance/day views; it
turns saved plan facts into per-category limits and a single daily spend
limit.

**Iron rule: planning writes only to the budget tables (`budget_lines`,
`budget_windfall`) and the service tables (`debts`, `goals`, `cushion`); never to Memory. Planning never writes to Finance.** A `nexus_budget` transaction
is created only by Kai, by hand, on an actual spend or income event — never
by `/budget`, plan Accept, or recalc. `plan["one_time"]` items are declared
intentions, not payments; they affect only the arithmetic of the recalc that
declared them.

## Schema

Budget has **no table of its own** — there is no migration, no
`*_table.py`, no repo for "budget". It reads from:

1. **`memories`** (see MEMORY.md) — budget facts identified by `key_name`
   prefix and category. The prefix↔category map is owned by
   `core/budget.py:BUDGET_KEY_TO_CATEGORY`. Examples, non-exhaustive — see
   that constant:
   - `income_` → `📥 Доход`; `постоянно_` → `🔒 Постоянные`;
     `лимит_` → `💰 Лимит`;
     `разовый_` → one one-time position each (fact `разовое: <name> — N₽`),
     saved on Accept for expense matching only.
   - `долг_` / `цель_` keys are what Haiku *emits*, but they are diverted at
     write time to the `debts` / `goals` tables — no such Memory row persists
     (see below).
   - the payday is a single Memory fact at exact key `budget_payday`
     (default `1` if absent).
   Amounts are parsed from the fact text by the regexes in `core/budget.py`
   (`LIMIT_AMOUNT_RE`, `INCOME_RE`, `PERMANENT_RE`, `ONE_TIME_FACT_RE`).
2. **`debts`** (own table, `core/repos/pg_debts_repo.py` /
   `core/repos/debts_table.py`, migration `q7r8s9t0u1v2`). Columns: `id`,
   `user_id`, `name`, `kind` (`CHECK kind IN ('i_owe','they_owe')`), `amount`,
   `deadline`, `strategy`, `monthly_payment`, `is_active`, timestamps. Unique
   on `(user_id, kind, lower(name))`. **The budget consumes only
   `kind='i_owe'` active rows** (`name`, `amount`, `deadline`, `strategy`,
   `monthly_payment`); `they_owe` is an asset and never touches the budget.
   Debt movements live entirely here — **they never become finance
   transactions**, so borrowed money is not counted as income in P&L.

   Write paths:
   - Bot commands (`_DEBT_CMD_RE` → `handle_debt_command`, regex-only): new /
     close / partial payment, all `kind='i_owe'`.
   - Free-text `долг X` → `save_memory` → `parse_and_store` (`долг_` key →
     `_parse_debt_from_fact` + `pg_debts_repo` upsert, not a Memory row; #6).
   - `/budget` Sonnet parse → `_save_debt` on Accept.
   - Mini App (#123): `POST /api/finance/debt` with `direction` ∈
     `borrowed` (i_owe, create) / `repaid` (i_owe, `reduce_amount`) /
     `lent` (they_owe, create) / `received` (they_owe, `reduce_amount`);
     `POST /api/finance/debt/close` (`{name, kind}` → `deactivate`).
   Lifecycle: `is_active` true → false; `reduce_amount` returns
   `(new_amount, closed, overpaid)` and flips `is_active` when it hits 0.
   Overpaid (`repaid` payment > remaining): the Mini App then offers
   «🛡 В подушку» → `POST /api/finance/cushion/deposit`
   (`source='debt_overpaid'`) or «оставить» — the same choice the bot's
   `overpaid_cushion` callback gives.
3. **`goals`** (own table, `core/repos/pg_goals_repo.py` /
   `core/repos/goals_table.py`, migration `a1b2c3d4e5f6`, #205). Columns:
   `id`, `user_id`, `name`, `target`, `monthly`, `saved`, `status`
   (`CHECK IN ('active','achieved','dropped')`), timestamps + `closed_at`.
   Unique on `(user_id, lower(name))`. The budget reads **active** rows only;
   `monthly` is the `goals_saving` term of the day-limit formula. Full detail
   (write paths, `saved` tracking, endpoints) in Operations → Goals below.
4. **One-time expenses.** The standalone command `разовый расход X` /
   `разовые: ...` is classified as `one_time_expense` (`core/classifier.py`,
   `_ONE_TIME_EXPENSE_RE`, checked before `memory_save`/`budget`) and
   written as an ordinary `nexus_budget` finance transaction via
   `nexus/handlers/finance.py:_write_one_time_expense` → `_save_finance`,
   type `💸 Расход` — that is a real spend, not planning.

   **Inside a composite `/budget` dump**, lines tagged `разовый:` are returned
   by Sonnet in a separate `one_time` array (not `fixed`), contribute to
   `one_time_total`/`already_spent` for the recalc, and on Accept
   `_save_budget_plan` writes: (a) one `разовый_<name>` Memory fact per
   position (matching only), (b) a `лимит_разовые` fact = `one_time_total`
   → the `📦 Разовые` limit category. It writes **nothing** to Finance
   (**planning never creates a finance transaction** — see the iron rule).
   The real transaction appears later when Kai reports a spend and
   `classify()` maps its description to `📦 Разовые` (see Model routing).
   `🔒 Фикс` / `лимит_фикс` is the same idea for `постоянно_*` positions.

On Accept, `_save_budget_plan` also upserts two checklist ✅ Задачи —
"Оплатить Фикс — {месяц год}" / "Оплатить Разовые — {месяц год}" — one
subtask per `fixed`/`one_time` position (`nexus/handlers/finance.py:
_upsert_budget_checklist`), skipped when that list is empty. Subtasks are
plain 🗒️ Списки items relating to the parent task (`task_rel`), the same
pattern `core/subtasks_handler.py` uses for the "📋 Подзадачи" button —
**not** `tasks.parent_task_id` (that column exists in schema but is unread
by any code path). Deadline = period end (`_period_bounds`); reminder = 3
days before, soft (no separate deadline job when a reminder is set — same
rule as ordinary task creation, `nexus/handlers/tasks.py:_do_save_task`).
Re-accepting the same period matches by exact task title, replaces its
subtasks instead of creating a duplicate task. Checking a subtask off is a
plain checklist tick — it has no automatic link to a finance transaction.

The limit display map (`лимит` link → emoji label) is owned by
`core/budget.py:LIMIT_DISPLAY` (includes `фикс` → `🔒 Фикс`,
`разовые` → `📦 Разовые`). These two are **not** in `_BUDGET_VARIABLE_CATS`
and take no part in `compute_limits` — their amount is the direct position
sum; they are parallel counters checked by the ordinary limit machinery
(`get_limits` / `_check_budget_limit`).

## Operations & contract

All in `core/budget.py` (pure async functions; no repo class):

- **get_limits()** → `{cat_link: amount}` — reads current `💰 Лимит`
  memories (`find_by_category`), extracts the category link and amount per
  fact. Skips facts where link or amount can't be parsed.
- **load_budget_data(user_id)** → `{"доходы", "постоянные", "цели",
  "долги", "лимиты", "разовые"}` — reads budget memories by key prefix
  (`find_by_key_prefixes(["income_", "постоянно_", "лимит_", "разовый_"])`,
  current rows only) plus active `i_owe` debts (`debts` table) and active
  goals (`goals` table, #205); parses each into a list of `{name, amount, …}`
  dicts (`цели[]` carries `saving == monthly` for the formula). Limits are de-duplicated by
  display name (the higher amount wins). `"разовые"` (`ONE_TIME_FACT_RE`) is
  the persisted one_time positions of the last accepted plan — its only
  consumer is `_build_sonnet_input` (see below), as a fallback for a
  recalc's empty session buffer.
- **budget_day_limit_from_plan(user_id, tz_offset=3)** → `int` — the
  daily spend limit from the saved plan (see Invariants for the exact formula).
  Returns `0` when there is no income or on any error. `tz_offset` is the
  viewer's personal timezone (Mini App passes `today_user_tz(tg_id)`'s offset);
  default `3` reproduces the pre-fix server-MSK behavior.

### Goals (`goals` table, #205)

A goal is a row in the **`goals`** table (`core/repos/goals_table.py` /
`core/repos/pg_goals_repo.py`, migration `a1b2c3d4e5f6`) — not a Memory row
any more. Columns: `id`, `user_id`, `name`, `target`, `monthly` (planned
contribution — the old `цель_*.saving`), `saved` (accumulated), `status`
(`CHECK IN ('active','achieved','dropped')`), timestamps + `closed_at`.
Unique on `(user_id, lower(name))`. `цель_подушка` was never a goal — the
cushion is its own table (CUSHION.md); the migration backfills the other
`цель_*` facts and archives them.

- **write paths** — the bot (`новая цель X 200к` / `убери цель X` /
  `достигла цель X` → `handle_goal_command`; and the `/budget` Sonnet-accept
  loop) via `_save_goal` / `_deactivate_goal`; the free-text `цель X` phrasing
  via `save_memory` → `parse_and_store` (`цель_` key → `_parse_goal_from_fact`
  + `pg_goals_repo.upsert`, not a Memory row — parallel to `долг_` → `debts`);
  the Mini App (`POST /api/finance/goal`, #44/#205). All converge on
  `PgGoalsRepo` (`upsert` / `set_status` / `add_saved`), name-matched
  case-insensitively.
- **rename** — `POST /api/finance/goal` with `prev_name` in the body:
  the old row is `set_status(..., 'dropped')`, the new name is `upsert`ed.
- **monthly feeds the budget** — `load_budget_data` reads
  `pg_goals_repo.list_active` into `цели[]` with `saving == monthly`, and
  that is the `goals_saving` term of the day-limit formula (Invariants).
- **`saved` is real (#205).** `POST /api/finance/goal/contribute`
  (`{name, amount}`) → `add_saved`; hitting `target` auto-flips
  `status` → `achieved`. Closed goals carry `status` (`achieved` vs `dropped`)
  and `saved`; the Mini App shows a progress bar and «достигнута» / «убрана».

## Invariants

- **Day-limit formula** (`budget_day_limit_from_plan`), term-by-term, each
  from its own source (**not** via `sum(лимит_*)` — that indirection drifted
  from this formula twice, #see history):
  ```
  remainder = income                       # sum(доходы[].amount)
            − fixed                        # sum(постоянные[].amount)               — Memory постоянно_*
            − one_time                     # лимит_разовые fact amount (0 if absent) — Memory
            − debts_monthly                # sum(долги[].monthly_payment > 0)        — debts table
            − cushion_contribution         # подушка.planned_contribution (0 if none) — cushion table
            − goals_saving                 # sum(цели[].saving == monthly)           — goals table (#205)
  day_limit = max(0, int(remainder / days_remaining))
  ```
  `income <= 0` → returns `0` immediately. Discretionary category limits
  (Продукты/Привычки/…) are **not** subtracted — `remainder` *is* the
  discretionary pool, so `remainder / days` is the daily spend allowance.
  **Not the same formula** as the Sonnet full-recalc path (which applies
  `already_spent` and `savings_from_last_period` — see Model routing); this is
  the lightweight day-limit computation used by the Mini App today view.
- **`days_remaining`** comes from `_period_days_remaining(payday, tz_offset=3)`:
  days from today (00:00 in the user's timezone `UTC+tz_offset`) to the day
  before the next payday, floored at `1`. Server budget period boundaries
  (`nexus/handlers/finance.py:_period_bounds`, `_today`, `_check_budget_limit`,
  `_period_spending`, `build_budget_message`, transaction dates) likewise take
  a `tz_offset` resolved from `core.location.get_user_tz(tg_id)`; `_MOSCOW_TZ` /
  default `3` is the fallback when a user has no stored zone (`user_settings`). `payday` is
  read from Memory key `budget_payday` (`_budget_payday`, default `1`).
- **Debts are sourced from the `debts` table**, not Memory; only
  `kind='i_owe'`, and only `monthly_payment > 0` contributes to the daily
  formula. Only the single nearest-deadline debt with a monthly payment is
  "active" in a period — see `nexus/handlers/finance.py` debt queueing
  logic (`debts_monthly` vs `queued_debts`).
- **Limits de-duplicate by display name** (`display_limit_name` via
  `LIMIT_DISPLAY`); the larger amount is kept.
- **Computation is stateless.** Each call recomputes from current Memory +
  `debts` + `goals`; no computed budget is persisted between calls — but an
  *accepted* plan's inputs (`лимит_*` / `постоянно_*` facts, debt strategies,
  goal rows) ARE persisted by `_save_budget_plan`, and stay static until the
  next accepted recalculation (see Human cheat sheet above — "what
  recalculates on its own").
- **Period-spend queries are scoped by `user_id`.** Every
  `core.repos.finance_repo._repo.query_records()` call in
  `nexus/handlers/finance.py` that has `user_id` in scope must pass
  it through — the repo defaults to `""` and silently returns records
  matching an empty `user_id` (i.e. none, for real users) if it's
  omitted. `_check_budget_limit` shipped without this for an unknown
  period (found+fixed: category progress `X/Y` always read `0` spent for
  any category, for every user); `_calc_free_remaining`,
  `build_budget_message`, `get_finance_period`, `_calc_impulse_status` and
  `_budget_period_review` had the same gap and were fixed alongside it.
  `_period_spending` doesn't have `user_id` in its signature at
  all — a separate, pre-existing gap, not covered by this fix.

## Lifecycle / status model

No lifecycle for the derived view itself — budget is recomputed per request.
The underlying stores follow their own lifecycles: budget memories are
soft-deleted/updated per MEMORY.md; debts have `is_active` (open → closed);
goals have `status` (`active` → `achieved` when `saved` reaches `target`, or
`dropped` on «убрать» / rename) with `closed_at`.

The **setup/recalc session**, however, does have a lifecycle, tracked in a
separate SQLite store (`nexus/handlers/finance.py:_bdb()`,
`pending_budget.db`, table `budget_pending` — moved under `/app/data` in the
#191 fix so it survives container restarts):
`collecting` → (`awaiting_debt_strategy` if 2+ debts without a strategy) →
`analyzing` (Sonnet call) → `has_plan` (plan shown, buttons active,
`bsetup_accept`/`bsetup_recalc`/`bsetup_adjust`/`bsetup_close` available) →
either `_save_budget_plan` (facts written) or session closed/expired.
TTLs: `_BUDGET_TTL` (60 min, collecting/adjusting), `_BUDGET_HAS_PLAN_TTL`
(15 min, has_plan — a shown-but-unaccepted plan expires and must be
recomputed), `_PAYDAY_TTL` (~25h, the "already sent today's payday review"
marker).

The Nexus `/budget` command with no active session and existing data
renders the saved plan and does **not** call Sonnet — see Model routing.
This render is `build_budget_message` (distinct from `_format_plan`, which
runs only on a fresh Sonnet recalc). Its **«💳 Распределяемые»** header =
`income − постоянные − лимит_разовые` (the discretionary pool `compute_limits`
divided; `лимит_фикс` is *not* subtracted again — постоянные already cover it).
The **«📊 Лимиты» / «📉 Потрачено» / «💳 Свободных · N₽/день»** block sums only
the discretionary limit rows: `🔒 Фикс` is omitted (shown in the Постоянные
section), `📦 Разовые` is shown as an informational row but excluded from the
per-day free-money math (not a daily spend). Old data with no `лимит_разовые`
fact → `one_time_limit = 0`, identical to pre-949fb10 behavior.

The **post-transaction «💳 Свободных: N₽ · M₽/день»** line (shown by
`_check_budget_limit` after any recorded expense — `_calc_free_remaining`) is a
distinct calc from the `/budget` render above and follows the spec formula
directly:

    Остаток на жизнь = Доход − Фикс − платёж по активному долгу
    Свободных        = Остаток на жизнь − Σ(дискреционные траты периода)
    /день            = Свободных / дней до конца платёжного периода

- **Доход** = `💰 Доход` transactions in the current pay period (returns `None`
  if `0` — nothing to divide).
- **Фикс** = `Σ budget["постоянные"].amount` (plan facts), subtracted as a
  whole-period forward obligation — *not* re-counted from transactions.
- **платёж по долгу** = `core.budget.pick_debt_payment` (first burning active
  debt only — same source as `_do_budget_calc` and the plan builder). Deferred
  debts (`monthly_payment == 0`) contribute nothing.
- **дискреционные траты** = `💸 Расход` in the pay period **excluding**
  `is_parallel_limit` categories (`🔒 Фикс` / `📦 Разовые`) — those have their
  own period bucket; counting them here would double-subtract Фикс. Same
  predicate as `_spent_today` / `budget_day_limit_from_plan`.
- **окно и делитель** = pay period (`_period_bounds` / `_period_days_remaining`,
  by the user's tz), **not** the calendar month. Goals (`goals.monthly`) are
  **not** subtracted — they sit after debts, not inside the life remainder.

## Callers

- Nexus — `nexus/handlers/finance.py` (`/budget`: `get_limits`,
  `load_budget_data`; `build_budget_message` renders the saved plan),
  `nexus/nexus_bot.py`.
- Mini App — `miniapp/backend/routes/finance.py` (`get_limits`,
  `load_budget_data`, `budget_day_limit_from_plan` for limit/goal views;
  `_serialize_goal` → `{id, name, target, saved, monthly, after}` — real
  `saved` since #205) and `miniapp/backend/routes/today.py`
  (`budget_day_limit_from_plan` for the day limit; `view=goals` also returns
  `debts` (i_owe) and `debts_incoming` (they_owe, #123)). Goal writes:
  `POST /api/finance/goal` (create / edit / rename via `prev_name`),
  `POST /api/finance/goal/close` (`{name, achieved}`),
  `POST /api/finance/goal/contribute` (`{name, amount}` → `goals.saved`) — #44/#205.
  Debt writes: `POST /api/finance/debt` (`{name, amount, deadline, direction}`),
  `POST /api/finance/debt/close` (`{name, kind}`) — #123. All in
  `miniapp/backend/routes/writes.py`.

## Model routing (from code)

`core/budget.py` itself uses **no LLM** — it is regex parsing plus
arithmetic. The default `/budget` message is built from the saved plan
without Sonnet (`start_budget_analysis`, "v3.0: /budget shows SAVED plan
from Memory. Recalc only via button").

The on-demand recalculation (`🔄 Пересчитать` / any text while a plan
session is open) uses Sonnet and picks one of **two different prompts**
(`nexus/handlers/finance.py:_run_budget_analysis`):
- **`has_existing_data == True`** (`load_budget_data` — Memory facts plus
  debts — already has *any* non-empty bucket) →
  full context via `_build_sonnet_input` + `BUDGET_SONNET_SYSTEM` (Шаг 1.5/1.6).
- **`has_existing_data == False`** (brand-new setup, empty Memory) →
  `_BUDGET_PARSE_PROMPT_LEGACY`, user's raw setup text only (no
  `_build_sonnet_input` context — no `income_from_memory`, `manual_limits`, etc.).

Both prompt schemas split recurring vs one-off into two arrays — `fixed`
(→ `fixed_total`, → `постоянно_*` + `лимит_фикс` on Accept) and `one_time`
(→ `one_time_total` for the recalc arithmetic; on Accept → `разовый_*`
Memory facts + `лимит_разовые`, **never** a finance transaction).

`one_time` is parsed by Sonnet from `context["user_messages"]` text (marker
`разовый:`/`разово:`), not a dedicated JSON field — so a recalc of an
*already-accepted* plan (`🔄 Пересчитать` on a plan that was already Accepted,
new `/budget` session, `state.buf` empty) would otherwise lose it: the prior
session's buffer is gone. `_build_sonnet_input` covers this — when
`user_messages` has no `разовый:`/`разово:` marker, it appends one
synthesized per persisted `разовые` position (`_ONE_TIME_MARKER_RE`); an
explicit marker already in `state.buf` takes priority and persisted facts
are not appended (no double-counting).
`one_time` is **not** in `fixed_total`; it is added into `already_spent`.

**Expense classification** (`core/classifier.py:classify`) takes an optional
`user_id`. When present, `_known_budget_positions` reads the current
`постоянно_*` / `разовый_*` facts and `_budget_positions_prompt` appends them
to the same Haiku call (no extra LLM request): if a spend's description
matches a known position by meaning, Haiku returns `category='🔒 Фикс'` /
`'📦 Разовые'` instead of the by-meaning category. No match → normal
categorization. A repeated spend against the same still-current position
matches again (no per-position "already paid" tracking).

Both prompts get `already_spent` (sum of `spending_by_category` — all
`nexus_budget` transactions this period, one-time expenses included, **plus
`one_time_total`** from the current dump) and `savings_from_last_period`
(carried in the `pending_budget.db` session state, set by
`_send_payday_review`) — the `spending_by_category`/finance part from the
**same** helper,
`_period_spending()` — extracted specifically so the two prompts can't
drift apart on this (they did once, see the `18500`/`15500` note above).

Both prompts also see **only** `_BUDGET_VARIABLE_CATS` (8 categories) as the
limit-category vocabulary — legacy via the `{budget_limit_categories}`
placeholder, Sonnet via the `budget_limit_categories` context field. The
full 19-item `FINANCE_CATEGORIES` (with the Arcana `🔮 Практика` /
`🕯️ Расходники` and income categories) is **not** exposed to the budget
prompts.

Sonnet is justified for both (long-form budget reasoning, debt-strategy
trade-offs); Haiku is used only for the smaller sub-parses along the way
(debt-strategy free text → `_parse_debt_strategy_with_haiku`, one-time
expense items → `_ONE_TIME_PARSE_SYSTEM`).

## Storage of the plan (#421, ADR-0058 section 7)

The plan is not a set of Memory facts. `budget_lines(id, user_id, kind_id, slug, name, category, amount, manual, is_active, ...)`
holds one row per income / fixed / one-time / limit line; `kind_id` points to the lookup `budget_line_kinds`
(codes: see migration `b8d0f2a4c6e1`); `(user_id, kind_id, slug)` is unique, `slug` is what the old memory key carried after its
prefix. A removed line stays as a row with `is_active = false`. `manual` replaces the old `[ручной]` tag of a limit.
`budget_windfall(user_id, period_start, amount)` is the impulse-limit counter of a payment period (not a fact).

- `core/budget_lines.py` is the only door: `lines()`, `save()`, `save_from_fact()`, `deactivate_missing()`, `windfall_*`.
  A writer that still speaks the old shape (`ключ` `лимит_кафе` + fact text) goes through `save_from_fact`;
  `core/memory.py:parse_and_store` diverts these keys the way it diverts `долг_` / `цель_`.
- `scripts/budget_move.py` moved the rows that existed before the change (dry run by default, `--apply`). `lines()` reads only the table: Memory
  holds no plan row, and the guard `memories_reserved_guard` (migration `e2a4c6b8d0f3`, list in `core/memory_reserved.py`) refuses a live row
  with a plan key (`income_`, `постоянно_`, `разовый_`, `лимит_`, `impulse_windfall_`) or a plan category on any path. After this the script's
  `--undo` has no working rollback without the code of the step before.
- The payday (`budget_payday`, one Memory fact) is not part of this move.

## Verify against code

- `core/budget_lines.py`, `core/repos/pg_budget_repo.py`, `core/repos/budget_tables.py`, migration `b8d0f2a4c6e1`,
  `scripts/budget_move.py`, `core/memory_reserved.py`, `tests/test_budget_move.py`, `tests/test_core_budget.py`,
  `tests/test_memory_reserved_guard.py`

- `core/budget.py` — `_period_days_remaining(payday, tz_offset)`, `BUDGET_KEY_TO_CATEGORY`, `LIMIT_DISPLAY`, regexes
  (`PERMANENT_RE`, `ONE_TIME_FACT_RE` et al.), `get_limits`, `load_budget_data`,
  `_budget_payday`, `_period_days_remaining`, `budget_day_limit_from_plan`,
  limit-math constants (`IRON_TRANSPORT`/`IRON_IMPULSE`/`IRON_TOTAL`,
  `PRODUCTS_TARGET`, `HABITS_CEILING`, `_PRIORITY_FLOOR`,
  `CUSHION_COMFORTABLE_RATE`, `BUDGET_TIGHT_THRESHOLD`), `compute_limits`,
  `_distribute_limits`, `PRIORITY_CHAIN`; #259: `CAT_LIFE`,
  `LIFE_BUDGET_CATEGORIES`, `split_life_and_habits`, `calendar_week_start_iso`
- `nexus/handlers/finance.py` — #259: `_limits_fields` (аггрегация +
  `_HABITS_WEEKLY_DIVISOR`), `_check_budget_limit` (роутинг Привычки/агрегат/
  ручной лимит на категорию, окно недели vs периода, перерасход → подушка
  напрямую); `_calc_impulse_status`/`_handle_impulse_overflow` удалены
- `miniapp/backend/routes/finance.py` — #259: `_view_month` (Привычки без
  limit/pct), `_view_limits` (два запроса: платёжный период для агрегата
  `CAT_LIFE`, календарная неделя для Привычек)
- `core/memory.py` — `CATEGORIES`, `_PARSE_SYSTEM` (постоянно_/долг_/цель_/
  income_ examples), `save_memory` → `parse_and_store`: `долг_` →
  `_parse_debt_from_fact` + `pg_debts_repo` (#6); `цель_` →
  `_parse_goal_from_fact` + `pg_goals_repo` (#205) — neither writes a Memory row
- `core/repos/goals_table.py` / `core/repos/pg_goals_repo.py` /
  `alembic/versions/a1b2c3d4e5f6_goals.py` — `goals` table + `PgGoalsRepo`
  (`upsert` / `set_status` / `add_saved` / `list_active` / `list_closed`); the
  migration backfills `цель_*` Memory facts and archives them (#205)
- `core/ru_morph.py` — `strip_case_ending` (debt-name morphology match, #136)
- `core/classifier.py` — `_MEMORY_SAVE_RE` (постоянн/обязательн dual
  support), `_ONE_TIME_EXPENSE_RE`, `_DEBT_CMD_RE`, `_GOAL_CMD_RE`,
  `_LIMIT_OVERRIDE_RE`, `_BUDGET_RE`, `classify()`/`process_item()` routing,
  `_known_budget_positions`/`_budget_positions_prompt` (expense→🔒 Фикс/📦 Разовые
  matching, `classify(user_id=...)`)
- `core/repos/memory_repo.py` / `core/repos/pg_memory_repo.py` —
  `find_by_category`, `find_by_key_prefixes`, `find_by_exact_key` (budget facts)
- `core/repos/debts_table.py` / `alembic/versions/q7r8s9t0u1v2_debts.py` — `debts` table (`kind` check, `is_active`, unique `(user_id, kind, lower(name))`)
- `core/repos/pg_debts_repo.py` — `upsert` / `reduce_amount` / `deactivate` /
  `list_active` / `list_closed` (per `kind`); `load_budget_data` reads
  `list_active(kind="i_owe")`; `_find_row_sync` (exact-lower then
  `strip_case_ending` fallback, #136)
- `nexus/handlers/finance.py` — `_save_goal` / `_deactivate_goal` (→ `pg_goals_repo`, #205) /
  `handle_goal_command` (goal commands), `_save_memory_entry` (shared
  `лимит_*` / `постоянно_*` upsert), `_save_budget_plan` goal loop (→ `pg_goals_repo`),
  `start_budget_setup`, `handle_budget_setup_text`,
  `start_budget_analysis`, `_run_budget_analysis`, `_build_sonnet_input`,
  `_period_spending` (shared already_spent/income-this-period source),
  `BUDGET_SONNET_SYSTEM`, `_BUDGET_PARSE_PROMPT_LEGACY`, `_format_plan`
  (fresh recalc render), `build_budget_message` (saved-plan render;
  discretionary base = income − постоянные − `лимит_разовые`),
  `_save_budget_plan` (`fixed` → `постоянно_*` + `лимит_фикс`; `one_time` →
  `разовый_*` facts + `лимит_разовые`, никогда не в Финансы),
  `_check_budget_limit` (matches `🔒 Фикс`/`📦 Разовые` like any limit),
  `handle_one_time_expense`, `_write_one_time_expense` (shared one-time
  writer, standalone command only), `_ONE_TIME_PARSE_SYSTEM`,
  `_BUDGET_VARIABLE_CATS` (the 8 limit categories fed to both prompts),
  `_apply_computed_limits`/`_limits_fields` (deterministic limit math),
  `BUDGET_TIGHT_WARN` (alias of `core.budget.BUDGET_TIGHT_THRESHOLD`),
  `_bdb`/`_BUDGET_DB` (session store), `_send_payday_review`,
  `handle_finance_pending` (custom-limit amount + windfall-split gate — kv, #208),
  `_notify_overpaid` / `on_overpaid_*` (debt-overpaid dialog, kv),
  `handle_windfall_income` (entry from classifier), `_is_windfall_income`,
  `_distribute_windfall_income` / `_compute_windfall_plan` / `_apply_windfall_plan`
  / `_send_windfall_manual_prompt` / `_windfall_manual_keyboard` /
  `handle_windfall_split_text` / `on_windfall_*` callbacks, `WINDFALL_MANUAL_THRESHOLD`,
  `_IMPULSE_WINDFALL_CAP` (#208)
- `nexus/nexus_bot.py` — `/budget` wiring, startup `proactive_budget_review`,
  `on_finance_clarify` (`fin_type_*`, live доход/расход clarify — `core.pending_kv`)
- `core/pending_kv.py` — SQLite-backed pending store for the clarify / windfall dialogs (#208)
- `core/classifier.py:process_item` — income branch → `finance.handle_windfall_income` (#208)
- `miniapp/backend/routes/finance.py` — limits/goals views (`_serialize_goal`), day limit
- `miniapp/backend/routes/writes.py` — `POST /api/finance/goal` (+`/close`, `/contribute` — #44/#205); `POST /api/finance/debt` (4 directions), `/api/finance/debt/close` (#123); `/api/finance/cushion/target`, `/api/finance/cushion/deposit`.
  `POST /api/finance`, `/api/finance/debt`, `/api/finance/goal/contribute`,
  `/api/finance/cushion/deposit` are idempotency-guarded (`Idempotency-Key` header
  → `idempotent()`) for the offline write queue (#189 / ADR-0025)
- `miniapp/backend/routes/finance.py` — `_view_goals` (`debts` / `debts_incoming` / `goals` / closed), `_serialize_debt` / `_serialize_goal`
- `miniapp/backend/routes/today.py` — `budget_day_limit_from_plan` (day limit)
- `docs/specs/MEMORY.md` — budget facts live in the `memories` table
