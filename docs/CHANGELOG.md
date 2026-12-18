# Changelog

Все заметные изменения проекта `nexus-arcana`.

Формат основан на [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/),
проект следует semver-подобной нумерации волн (Nexus vN.x, Arcana vN.x,
Lists vN.x, Memory vN.x).

## [Unreleased]

### Added
- 📦 Выгрузка всех данных владельца одним архивом и импорт в пустую базу ([#386]): `scripts/export_all.py` (по `--user-id` или `--tg-id`, `--out` с правами 600 и отказом писать внутрь репозитория, или `--stdout` для `docker exec … > файл`) собирает `tar.gz`: JSON на сущность (память со всеми статусами и привязками, люди, коты, задачи, работы, заметки, списки, финансы, Аркана, брони, Ателье), манифест с числом строк и ревизией миграций, Markdown-сводку памяти по людям. Набор таблиц берётся из схемы базы: всё с `user_id` выгружается само, остальное обязано быть классифицировано (дочерние через родителя, справочники, исключённые с причиной), иначе выгрузка и тест падают. Секреты не выгружаются (токен брони получает новое значение при импорте), векторы пересоздаются скриптами. `scripts/import_all.py` поднимает архив в пустую базу той же ревизии одной транзакцией, сохраняя id и время; `--dry-run` откатывает, `--check` выгружает ещё раз и сравнивает по строкам. Спека `docs/specs/EXPORT.md`, ADR-0051.
- 💡 Недельный пинг «не разобранные заметки» больше не считает идеи ([#385]): заметки с тегом «идея» не входят в счёт, список и поиск их по-прежнему показывают.
- 🔎💡 MCP: наблюдения и идеи для kai-mcp ([#384]). **Наблюдения:** `POST /api/mcp/memory/propose` под тем же `MCP_MEMORY_WRITE_TOKEN` — агент предлагает факт о Кай, который вывел сам. Те же проверки, что у записи, но только про Кай и без здоровья и СДВГ (`others_not_allowed`, `health_not_allowed`), статус всегда `pending`, `source = 'mcp_observation'`, в ответе только id и статус; поиску не видно, пока Кай не ответит. В Nexus приходит «🔎 Claude заметил: … Верно?» с кнопками «✅ Да» (confirmed) и «❌ Нет» (rejected), повторное нажатие ничего не меняет. Факт с тем же ключом: отклонённый — `already_rejected`, ожидающий — `already_pending`, подтверждённый — `already_known`; ничего не пишется и не присылается (перефразированный факт — другой ключ и так не ловится, см. ADR-0050). Лимит 10 в сутки, отдельно от записи. **Идеи:** заметка Nexus с существующим тегом «идея», без LLM, без срока и напоминаний; отдельный токен `MCP_NOTES_TOKEN` (`/api/mcp/notes/idea`, `/ideas`, `/idea/undo`, всё в теле, правила токенов как в ADR-0049, остальные MCP-шлюзы его не принимают); текст 1..500 символов в одну строку, теги только из существующих, новых не создаём. Список отдаёт последние N идей (20 по умолчанию, до 50) без архивных. Кай приходит «💡 Claude записал идею: …» с кнопкой «↩️ Отменить» (архив, свои записи, 7 дней, журнал `mcp_note_writes`, миграция). Тексты не пишутся ни в журнал, ни в алерты. ADR-0050 (`docs/CASES/0050-mcp-observations-and-ideas.md`), спеки `docs/specs/MEMORY.md` и новый `docs/specs/NOTES.md`.
- 🧠 MCP: запись в Память и отмена для kai-mcp ([#380]): `POST /api/mcp/memory/remember` и `/undo` под отдельным токеном `MCP_MEMORY_WRITE_TOKEN` (всё в теле, Bearer обязателен, 10 неверных попыток за минуту → 429, токен не равен другим служебным и не открывает чтение); LLM не вызывается: Nexus проверяет поля, сам находит человека или кота и пишет. Пишутся только открытые темы ADR-0048, здоровье и СДВГ — только про Кай; практика, фигуранты, бюджет, долги и цели отклоняются (`closed_topic`). Про Кай — сразу; про одного найденного человека — сразу, но здоровье другого человека уходит в `pending` и не видно поиску; тёзки и неизвестное имя ничего не пишут (тёзки — кандидатами, карточку никто не заводит); кот — `cat_id` и блок `unsorted`. Ключ строит код, повтор обновляет запись, `source = 'mcp'`; каждая запись — одна транзакция с журналом `mcp_memory_writes` (миграция). Владелице в личный чат приходит «🧠 Claude запомнил: … → о ком» с кнопкой «↩️ Отменить» (`notify_user` получил необязательную inline-клавиатуру); кнопка и `undo` зовут одну функцию: отмена своей записи в течение 7 дней, новый факт архивируется, обновлённый возвращается к прежнему состоянию, если текст с тех пор правили — отказ, повтор ничего не меняет. Лимиты: 50 записей и 50 отмен в сутки. Тексты фактов не пишутся ни в журнал, ни в алерты (в лог-группу уходят тип и id). ADR-0049 (`docs/CASES/0049-mcp-memory-write.md`).
- 🧠 MCP: поиск по Памяти для kai-mcp ([#379]): `POST /api/mcp/memory/search` под отдельным токеном `MCP_MEMORY_READ_TOKEN` (запрос только в теле, Bearer обязателен, 10 неверных попыток за минуту → 429, токен не равен другим служебным); открыты темы Люди, Предпочтения, Работа, Быт, Паттерн, Инсайт, Коты (включая здоровье кота), а Здоровье и СДВГ — только про владельца; практика, фигуранты, бюджетные категории, пустая и неизвестная категория и служебные ключи закрыты; чужое здоровье закрыто в любой категории (чья запись — по `person_id`, `cat_id`, `related_to` и именам других людей, при сомнении скрыть). Фильтр тем стоит внутри запросов `core/memory_search` до отбора top-k на всех путях (прямой, гибридный, дни рождения), остальные вызовы `answer` не меняются; без LLM и реранка; до 10 фактов, тёзки отдельными блоками, в ответе всегда одна и та же заметка о закрытых темах; запросы и тексты фактов не пишутся в журнал. Список тем привязан к токену и может только сузиться (`MCP_MEMORY_READ_TOPICS`). ADR-0048 (`docs/CASES/0048-mcp-memory-search.md`).
- 🔮 Arcana: запись ритуала или расклада больше не закрывает повторяющуюся Работу клиента насовсем ([#378]): `close_work_as_done` сдвигает серию через `complete_recurring_work` (теперь в `arcana/work_cycle.py`), одноразовая закрывается как раньше; привязка `work_id` к записи сохраняется, ошибка сдвига не роняет запись и не закрывает Работу; запись после «Готово» в тот же день второй раз не сдвигает. Кнопка ✅ на напоминании Работы передаёт id нажавшего явно: раньше владельцем оказывался бот (у сообщения под кнопкой `from_user` — бот), получатели не находились и напоминание шло только в текущий чат (#306). Тем же способом (`core.utils.message_as_actor`) исправлены другие callback'и, передававшие `call.message` в код, читающий `message.from_user`: шаги отчёта по ритуалу, выбор «планирую/сделала» и «что это за текст» в Arcana, фото клиента, настройка бюджета в день зарплаты.
- 🔮 Arcana: «Готово» на повторяющейся Работе в Mini App сдвигает серию, а не закрывает её ([#375]): та же `complete_recurring_work`, что у кнопки напоминания и завершения из чеклиста (следующий цикл строго после сегодняшнего дня, статус остаётся «open», повторное «Готово» в тот же день ничего не меняет, без стриков по ADR-0023). Одноразовые работы закрываются как раньше. Тест: три входа дают одинаковый итог.
- 🔁 Nexus: «сделано» на повторяющейся задаче больше не закрывает серию насовсем ([#376]): reply на плашку напоминания, трата, закрывающая задачу, завершение задачи из чеклиста и правка «статус = готово» идут тем же путём `complete_recurring_task`, что кнопка и Mini App (серия сдвигается, статус «In progress», повторный ответ в тот же день ничего не пишет); признак повтора один на все входы (`is_recurring_task`: «Повтор» или «Время повтора»); правило «сдвинуть или только отметить» вынесено в `plan_done_shift` рядом с `shift_cycle`. Тест: девять входов дают одинаковый итог. Одноразовые задачи закрываются как раньше.
- 📅 Apple Календарь: отдельный `.ics`-фид только с задачами Nexus для уведомлений ([#372]): `/feed/nexus/<токен>.ics` со своим токеном (старый фид и его токен не менялись), без работ Arcana, броней, клиентов и практики; в фид попали задачи с напоминанием без дедлайна (слоты Зари они по-прежнему не занимают); сигнал (`VALARM`) в момент напоминания, иначе дедлайна, у «весь день» без напоминания в 10:00 по поясу пользователя; закрытые, отменённые и просроченные не отдаются, у повтора одно событие на ближайший цикл, UID стабильный; выборка строго по `user_id`; в Mini App кнопка «Подключить Apple Календарь» (`webcal://`), ссылка секретная и не попадает в логи (фильтр access-лога uvicorn); ADR-0047.
- 🔔 Напоминания больше не теряются при создании задачи ([#373]): кнопки «Задача» (неясный текст и выбор Аркана/задача) идут через общий `create_task_from_text` → `_do_save_task` вместо сырого текста в названии; дата и время из `parse_when` без LLM, «напомни …» = напоминание, остальное = дедлайн, из названия уходит только распознанный хвост, «вечера/дня/ночи» учитываются; дата без времени → спрашиваем время, «напомни» без понятной (или с прошедшей) даты → спрашиваем когда, молча не сохраняем; uid берётся из `query.from_user`. Форма Mini App отправляет «🔔 Напоминание» (`reminder_min` в `POST /api/tasks`), пишет его в PG и сразу ставит job; без даты и времени задачи или с прошедшим временем — ошибка в форме.
- 🔁 Mini App: «Сделано» на повторяющейся задаче теперь сдвигает серию так же, как бот ([#374]): один общий путь `complete_recurring_task` (журнал, стрики, сдвиг, перепланирование job); напоминание в прошлом или сегодня уходит на следующий цикл после сегодняшнего дня, в один из следующих дней дата не меняется, только отметка; повторный тап в тот же день по поясу пользователя ничего не пишет; повтор без «Времени повтора» остаётся «In progress» и больше не получает Done; `GET /api/tasks` отдаёт `done_today` и `next_date`, в списке «✓ сегодня, следующий раз …» (переживает обновление страницы). Та же ошибка у работ Arcana — [#375].
- 🔁 Напоминания: повторяющаяся серия без ответа больше не стоит до рестарта ([#370]): periodic re-arm сдвигает её через `shift_cycle`, когда наступил срок следующего цикла (внутри цикла молчит, живое «🔔» не дублируется), одним сообщением за все пропущенные циклы; Nexus и Arcana на одном движке, паритетные сценарии и прогон «3 дня без ответа»; ADR-0043 п. 9.
- 🔔 Алерты ops-группы: общий шаблон (`core/ops_alert.py`, как у ops/ops-notify.sh в heylark-infra: `<эмодзи> <b>☀️ nexus</b> · слово`, заголовок, курсивная строка), в алерт об ошибке НЕ идут текст пользователя, ответ модели и текст исключения (только тип, код, класс, место в коде; полный текст в логах контейнера); Заря на общем обработчике (⭐ zarya, топик 1182); транзиентные сбои Telegram/сети считаются (`core/ops_transient.py`, `/tmp/ops_transient.json`) и дают один алерт на всплеск и «восстановлено»; billing/auth Anthropic кроме личек ещё и в топик Nexus; три пинга «поднялся» убраны (деплой сообщает CI, падение сообщает host-монитор); деплой-сообщения CI через `dontkaiad/ops-notify` по SHA (deploy_ok по изменённым путям, падение во все три топика); `scripts/ops_test.py` (самоудаляющийся живой тест); ADR-0042.
- 🔮 MCP: создание личной практики для kai-mcp по отдельному токену `MCP_PRACTICE_TOKEN`: `POST /api/mcp/practice` создаёт работу Arcana БЕЗ клиента (метод `create_personal` не принимает клиента, заметки, повтор и напоминание; тело из пяти полей, лишние дают 422), только создание, без переноса, правки и удаления; 422 `client_name_in_title`, если в названии имя клиента (без указания, какое); категория из шести и приоритет из белых списков; работа с датой без времени слот Зари не занимает, расклад и ритуал с временем занимают час, как у бота, с предупреждением о пересечении с бронями друзей (`conflicts`, без имён); сообщений в чат и напоминаний нет, алерт в лог-группу; 20 в сутки; ADR-0040 (`docs/CASES/0040-mcp-arcana-practice.md`).
- 🔌 MCP: создание и перенос задачи теперь предупреждают о пересечении с бронью друга: в ответе `conflicts` (только дата и время), в закрытый топик алерт с именем; длительность по правилу `busy.py` (60 минут или `duration_min`, без времени весь день), считаются только брони `pending` и `confirmed`, не прошедшие, владельца; задача создаётся и переносится в любом случае, брони и расчёт занятости не меняются; ADR-0039.
- 🔌 MCP: запись для kai-mcp по отдельному токену `MCP_WRITE_TOKEN`: `POST /api/mcp/tasks` (создать задачу) и `POST /api/mcp/tasks/{id}/reschedule` (перенести срок), только эти два маршрута, лимиты 20 и 30 в сутки, алерт в лог-группу; нельзя менять название, заметку, статус и удалять, нельзя переносить чужие, закрытые, повторяющиеся, ситтера, кошачьи и привязанные к брони задачи; ADR-0039 (`docs/CASES/0039-mcp-write-tasks.md`).
- 🔌 MCP: `GET /api/arcana/reminders` для kai-mcp (под тем же Bearer-шлюзом): открытые работы практики на сегодня и ближайшие `days` дней плюс просроченные, в каждом элементе только пять ключей (время, вид, категория, приоритет, просрочено), без клиентов, заголовков, заметок и id; просрочка по календарной дате как в списке работ; ADR-0038.
- 🔌 MCP: `GET /api/tasks` читается по Bearer-токену `MCP_READ_TOKEN` для своего MCP-сервера (kai-mcp); шлюз висит только на этом маршруте, чужая схема Authorization идёт обычным входом, задачи «Практика» и «Расходники» не отдаются, ADR-0038 (`docs/CASES/0038-mcp-read-tasks.md`).
- 🐾 Коты: владелец размечает «Неразобранное» из приложения cats: `GET /api/cat-health/facts/unsorted` и `PATCH /api/cat-health/facts/{id}/block` под токеном здоровья (токен владельца).
- 🐾 Коты: ситтер видит факты только открытых блоков (cat-care, /ask, читающий токен `/api/cats`); `blocks` в cat-care; закрыта дыра: /ask отдавал факты карточки «Я» про котов; лимиты 600 знаков / 40 общих фактов.
- 🐾 Коты: блок факта (profile | care | health | relations | owner | unsorted) определяет, кто его видит; ставится в том же вызове Haiku, NULL = закрыто, владелец размечает `PATCH /api/cats/facts/{id}/block`; миграция `d3f5a7c9e124`; кейс 0037, эвал `cat_block_eval`.
- 🧠 Память: кейс 0035 — «Я» разобрана по цитате (автор + лицо), а не по роду: категории (ключевые слова + Haiku), перевод текстов в ж.р. со строгим валидатором, дедуп без LLM; ссылки на `docs/CASES/0035-self-attribution.md`.
- 🔮 Работы-как-задачи: self-клиент «Кай» авто-создаётся при первом личном расклад/ритуале ([#154]); done-оркестратор — любое выполненное событие без открытой Работы заводит и закрывает её (`link_practice_record`) ([#154]); вопрос `[🌟 Себе] / [👤 Для клиента]` только при полной неоднозначности ([#154]); Работы клиента на карточке (бот + Mini App, табы Активные/Завершённые, `list_by_client`) ([#154]).
- 🃏 Расклады: `sessions.ritual_id` — связь расклада-просмотра с ритуалом (маркеры «после ритуала / спустя N дней»), обе стороны в Mini App (`from_ritual` / `linked_sessions`); миграция `b2c3d4e5f6a7` ([#84]).
- 🧠 Память: категория `🎭 Фигуранты` — словарь «кодовое слово → фигурант», парсер сессий Арканы тянет её в промпт (`get_figurant_facts`), `session_name` = `{Клиент} — {кодовое} ({фигурант})` ([#85]).
- 🗒️ Списки: Mini App — тапабельные карточки Покупок/Инвентаря → шит правки (магазин / заметка / категория), `PATCH /api/lists/{id}` ([#45]); Arcana 🛒 Покупки + 📋 Чеклисты по контексту ([#45]).
- 🎨 Единая типо-шкала: CSS-токены `--t-*` + JS-зеркало `T`, 3-уровневая иерархия во всём Mini App ([#60]).
- 🧠 Память Mini App: RAG semantic-fallback (Voyage + Haiku-реранк) в `GET /api/memory` при <3 ILIKE-хитах; создание записи из FAB через общее ядро бота (`parse_and_store`), уведомление в Nexus; обратимая «неактуально» (`PATCH /api/memory/{id}`, `include_inactive=1`) ([#6]).
- 🔮 Работы / 📖 Гримуар: создание из Mini App — структурные формы `POST /api/arcana/works` и `POST /api/arcana/grimoire` (без Haiku), `/api/categories?type=work|grimoire` ([#203]).
- 🃏 Расклады / 🕯 Ритуалы: финансы на карточках Mini App — `debt` / `source` / `barter_what`, общий `core.payment.source_label` ([#7], [#8]).
- 🕯 Ритуалы: `consumables_written_off` — факт списания расходников из инвентаря виден в Mini App (миграция `f1a2b3c4d5e6`) ([#8]).
- 🔮 Работы: `reminder` / `reminder_time` в `/api/arcana/works` (паритет с задачами Nexus), «🔵 запланирован» бейдж, «✅ выполнено» хвост из закрытых раскладов/ритуалов ([#10], [#203]).
- Связь Работа↔Расклад/Ритуал видна в Mini App (`from_work` reverse-link) ([#10]).
- `core/ru_morph.py` — падежный стеммер (вынесен из `core/memory`), общий с матчером имён долгов ([#136]).

### Changed
- 🚀 Деплой: `scripts/deploy.sh` лежит в репо, перед `alembic upgrade head` проверяемый `pg_dump` в `~/backups` (последние 7), при сбое деплой останавливается; ставится на VPS вручную; кейс 0014.
- 🧰 CI: ESLint (`no-undef`, `react/jsx-no-undef`) и job `frontend` (`npm run lint` + build) в `.github/workflows/test.yml`.
- 💰 Цели вынесены из `memories` в таблицу `goals` (миграция `a1b2c3d4e5f6`, backfill из `цель_*` фактов) — как долги в `debts`; `цель_` диверсится на записи ([#205]).
- 📅 Календарь Nexus: page-title, ровный ритм блоков, единый цветовой словарь сетки месяца, читаемая карточка «сегодня» в Неделе (плотный фон вместо стекла) ([#50]).
- 🔥 Карточка стрика в «Мой день» — fluid: тянется как соседние плитки, солнечный сигил фикс. размера и всегда внутри ([#207]).
- `docs/ARCHITECTURE.md`: таблица роутинга моделей, инвентарь SQLite-состояния вне Postgres, секции паттернов и анти-паттернов; README — mermaid-диаграмма + quick-start ([#17]).
- Owner-key колонка `user_notion_id` → `user_id` во всех 14 таблицах ([#144]); PK `core_identity.notion_id` имя сохраняет ([ADR-0024]).
- Два Telegram-аккаунта владельца сведены в один `user_id` — owner-scoped чтение памяти больше не фрагментируется по устройствам (миграция `e067a1b2c3d4`) ([#202]).
- `GET /api/memory`: любая строка категории «💰 Лимит» уходит в сгруппированный вид, не протекает карточкой во flat-список ([#6]).

### Fixed
- 🛠️ Nexus: правка последней задачи — reply на карточку всегда правит её задачу, окно `last_task` 10 минут (продлевается успешной правкой) с потолком 30 минут; даты из текста разбираются кодом (`parse_when`) и перекрывают ответ модели при создании и правке; вопрос о задачах — интент `question`; кейс 0041.
- 🛠️ Хранение: 15 SQLite-баз живут в `data/` на volume (`core/data_paths.py`), перенос из корня при старте без перезаписи, лог `persistent db …` и страж-тест против `.db` в корне; контейнер пересоздаётся на каждом деплое; кейс 0040.
- 🛠️ Mini App: `ErrorBoundary` на корне, в шитах и формах правки (ошибка формы больше не белый экран); ошибка `forSitter` в форме правки задачи; `fmtDate` вынесена на уровень модуля (карточка ритуала).
- 🛠️ Mini App: дедлайн «на весь день» не показывает `03:00` (`extract_time(..., all_day)` во всех местах чтения), правка только даты оставляет дедлайн all-day, время подставляется только при явном `deadline_time`.
- Напоминания Nexus: пропущенное одноразовое уведо больше не дублируется «⏰ Пропущено» на каждом рестарте — `reminder` обнуляется после отправки (`clear_reminder`) ([#206]).
- Гримуар: декартово произведение в `_list_by_category_sync` (SAWarning в тестах) ([#9]).
- Работы: архивные (soft-deleted) работы протекали в `/works` — унифицировано на `_TERMINAL_STATUS = ("done", "archived")` ([#95]).
- Долги: матч имени теперь падеже-независимый («долг Ивану» ↔ «вернула Ивана»), без фаззи-матча опечаток ([#136]).
- Клиенты: ДР из скриншота не перезаписывается молча — при расхождении спрашивает `[✅ Обновить] / [↩️ Оставить]` ([#102]); заметки клиента мёржатся на свежем pending-состоянии (гонка) ([#101]).
- `source="auto"` пишется только `core/location.py`; `save_memory`/`save_parsed` всегда `"manual"` ([#148]).

### Removed
- 🗑️ БД: удалены две ручные копии таблиц, не входившие в схему ([миграция `c3e5a7b9d1f2`](../alembic/versions/c3e5a7b9d1f2_drop_manual_backup_copies.py)): `memories_deleted_bak` (целые строки удалённых из Памяти фактов; удалённое должно исчезать полностью) и `person_accounts_bak` (копия без ссылок). Копии `memories_subject_bak` и `memories_text_bak` остаются: на них как на источник отката ссылаются разовые скрипты. Данные уже есть в ночных дампах до истечения их срока хранения (14 дней на сервере, 30 на маке); перед миграцией деплой делает свежий дамп.
- Мёртвые `notion_id`-колонки (5 таблиц, кроме `core_identity.notion_id`) + backfill-скрипты под них ([#149]).
- `memories.value_text` (никогда не заполнялась) ([#146]).
- `core/memory._save_debt_from_memory` (0 вызовов после `parse_and_store`) ([#6]); frontend `_SessionDetailLegacy` (мёртвый), финансовая строка перенесена в живой `SessionPagerOverview` ([#204]).

### В работе
- Ручное тестирование волны Arcana v8 (фото клиентов / объектов / ритуалов, ДР, парсинг скриншотов TG-профилей, бартер-флоу).
- Whisper для голосовых (ждёт пополнения OpenAI credits).
- Лендинг-букинг после покупки `kailark.com`.
- RPi3 деплой; долгосрочно — миграция в свою инфру (VPS, PostgreSQL).

---

### Known issues
- `tests/test_care_period_auto.py::test_get_is_not_allowed_on_the_auto_route` падает (404 вместо 401/405), не разобрано.

## [Lists v1.2.5 / Memory v1.2.4] — 2026-05-08

### Added
- 💻 Техника как категория списков (Haiku few-shot).
- Alias resolver памяти — канонизация связи через regex-маркеры (issue #2).

### Fixed
- Recurring tasks: остаются в `In progress` с completion timestamp; Mini App прячет today-completed повторяющиеся из расписания (issue #1).
- `core/memory`: алиасы сводят синонимы к существующим записям.
- `finance-cats`: убраны 🤖 Боты из classifier prompt (PR #20).

### Docs
- README обновлён: текущий статус, lists v1.2, Mini App, GitHub Issues.
- `BACKLOG.md` архивирован после миграции в Issues.
- `NOTION_DATABASES_v4.md` пересобран из live Notion API.
- Категории констант синхронизированы со схемой Notion (🔄 Бартер, 🎲 Импульсивные, 🔮 Практика, 🕯️ Расходники).

---

## [Lists v1.2] — 2026-05-06

### Added
- Планируемые цены, магазины-источники, группы, этапы, агрегатные суммы для 🗒️ Списков.
- Mini App checkout: чек на покупку → авто-расход в 💰 Финансах.
- Список покупок: regex `добавь в [группа]:` + Haiku few-shot для grouped lists с ценами.

### Changed
- Бюджетный intercept не срабатывает на list/task/note команды; кнопка закрытия + 15-мин TTL для `has_plan`.

### Fixed
- `core/layout`: smart guard для mixed-script и брендовых имён + structured logging.

---

## [Arcana v8.0] — 2026-05-03

### Added
- Касса P&L (`core/cash_register.py`): income / expense / salary / cash / barter; self-client исключён.
- Выплата себе через категорию 💰 Зарплата (Бот=Nexus).
- Бартер-чеклисты с reply-парсингом («отдала / вместо / закинула 1500₽»).
- Фото клиентов / ритуалов / объектов клиента (с заметками); парсинг скриншотов TG-профилей.
- День рождения клиентов.
- Self-client THE ONE дизайн (холо-фольга + живой глаз + сигил + Architect Badge).
- Инвентарь в Mini App (segment-toggle на вкладке Ритуалы + локальный FAB).
- `ritual_writeoff` — списание расходников после ритуала (Haiku-парсер + inline kb).
- Полный паритет памяти с Nexus (router intents + auto-suggest на 3+ повторений + `get_memories_for_context` в rituals).
- Preview-flow для работ (паритет с Nexus tasks).
- Intent split planned/done с auto-relation Работа↔Ритуал/Расклад; deadlines + reminders.

### Changed
- `core/cloudinary_client.py`: единый upload helper, разные folder'ы (sessions / rituals / clients / client-objects).
- Mini App Arcana: спинер с halo pulse, FAB на всех табах, объединённая касса.
- E2E тесты: cash / payself / barter / inventory.

### Fixed
- `analyze_image`: исправлен баг.
- Триплеты: edit/remove кнопки в multi-flow, session merge by name.

---

## [Wave 8.x — Mini App glass redesign] — 2026-04-24..2026-05-01

### Added
- Дизайн Nexus×Arcana: Newsreader, CSS glass, hero-карточки.
- Анимированный фон по погоде (дождь/снег/туман/облака/ясно).
- Стеклянные подложки у метрик в «Мой день».
- Календарь: задачи на дедлайне и напоминании, RU-холидеи, weekend tint, recurring expand из «Повтор» select.
- Drill-down финансов схлопывает синонимы из памяти; split-расход; долг-таб.
- СДВГ-профиль группами как в боте; «Мой день» всегда показывает Расписание.
- Категории списков/памяти из схемы Notion целиком.
- При создании чеклиста — родительская задача + relation.

### Fixed
- Чекбокс задачи пишет `Status=Done` в Notion; done/delete для чеклистов без relation на юзера.
- Контент bottom-sheet больше не уезжает под таб-бар.
- Дни в «Неделя» кликаются и меняют выбранный.
- Стекло не вытекает за карточки; чистый фон Arcana.

---

## [Nexus v9.x] — 2026-04..2026-05

### Added
- Per-task streaks для повторяющихся задач (sqlite + Mini App sheet).
- Recurring tasks через `every_Nd` interval trigger; auto-cancel напоминания при done.
- СДВГ-tip на главном Mini App (Haiku).
- Closed task read-only sheet + restore button; archive исключён из active.
- Календарь Mini App: full RU production calendar (xmlcalendar.ru — переходы, короткие дни, рабочие выходные).

### Changed
- Cloudinary: поддержка `CLOUDINARY_URL` и отдельных `CLOUD_NAME`/`API_KEY`/`API_SECRET`.
- Tabbar inactive icons: темнее (`sky.text`).

### Fixed
- Double 🔄 в schedule rows (адаптер уже добавляет префикс).
- Recurring task done — корректное снятие job из scheduler.

---

## [Бюджетная аналитика и финансы] — 2026-03..2026-04

### Added
- `/budget` бюджетная аналитика на Sonnet (`core/budget.py`).
- Payday review с дедупом через отдельную SQLite-таблицу (TTL 25h).
- Лимиты с дедупом по display name.
- Категория-коррекция: `измени категорию` после finance → обновляет финансы, не задачу.
- Перехват «это доход/расход» в Python до Claude API.

### Fixed
- Сохранение `last_payday_reminder` при reset бюджет-стейта.
- Без savings когда лимиты сильно урезаны.
- Deactivate removed fixed expenses в Notion при сохранении бюджета.

---

## [Arcana CRM фундамент] — 2026-03

### Added
- Полный flow создания клиента (multi-message: текст / фото / контакт / голос).
- `find_or_create_client` ищет в БД, предлагает обновить если найден.
- Аккумуляция инфы клиента из нескольких фото, merge с текстом при создании.
- Photo without caption → asks what it is (вместо auto-tarot).
- Интеграция Nexus ↔ Arcana через `/help` и `/fixstreak`.

### Fixed
- Frozen `Message` — текст через `_text` параметр, без `msg.text` assignments.
- Перехват любого `pending_client` стейта для фото/текста, не только `awaiting_info`.
- Restore streak из Notion-истории.

---

## [Initial wave] — 2026-03-18

### Added
- Двойная архитектура Telegram-ботов: ☀️ Nexus + 🌒 Arcana.
- Notion схема: 12 баз AI_Agents (Nexus tasks, Arcana clients/sessions/rituals/works, общие finance/memory/lists/users/errors).
- Claude API роутинг: Haiku для рутины, Sonnet для трактовок / бюджета / СДВГ-советов / Vision / Arcana session summary.
- `core/preprocess.py`: layout EN→RU + Haiku spell-correction с whitelist (78 RU-карт Таро + ~30 эзо-терминов + имена клиентов).
- `core/reply_update.py`: reply на сообщение = дополнение записи (TTL 30 дней).
- Reminder scheduler через apscheduler.
- Pending state в SQLite (`pending_tarot.db`, `pending_works.db`, `pending_lists.db`, `pending_clients.db`).
- Memory: save / search / deactivate / delete / `get_memories_for_context` / `auto_suggest_memory`.
- Vision: фото чеков (Sonnet).
- Mini App MVP: FastAPI backend + React+Vite frontend.

[Unreleased]: https://github.com/dontkaiad/nexus-arcana/compare/main...HEAD
[#6]: https://github.com/dontkaiad/nexus-arcana/issues/6
[#7]: https://github.com/dontkaiad/nexus-arcana/issues/7
[#8]: https://github.com/dontkaiad/nexus-arcana/issues/8
[#9]: https://github.com/dontkaiad/nexus-arcana/issues/9
[#10]: https://github.com/dontkaiad/nexus-arcana/issues/10
[#95]: https://github.com/dontkaiad/nexus-arcana/issues/95
[#101]: https://github.com/dontkaiad/nexus-arcana/issues/101
[#102]: https://github.com/dontkaiad/nexus-arcana/issues/102
[#136]: https://github.com/dontkaiad/nexus-arcana/issues/136
[#144]: https://github.com/dontkaiad/nexus-arcana/issues/144
[#146]: https://github.com/dontkaiad/nexus-arcana/issues/146
[#148]: https://github.com/dontkaiad/nexus-arcana/issues/148
[#149]: https://github.com/dontkaiad/nexus-arcana/issues/149
[#202]: https://github.com/dontkaiad/nexus-arcana/issues/202
[#203]: https://github.com/dontkaiad/nexus-arcana/issues/203
[#204]: https://github.com/dontkaiad/nexus-arcana/issues/204
[#45]: https://github.com/dontkaiad/nexus-arcana/issues/45
[#50]: https://github.com/dontkaiad/nexus-arcana/issues/50
[#60]: https://github.com/dontkaiad/nexus-arcana/issues/60
[#84]: https://github.com/dontkaiad/nexus-arcana/issues/84
[#85]: https://github.com/dontkaiad/nexus-arcana/issues/85
[#154]: https://github.com/dontkaiad/nexus-arcana/issues/154
[#205]: https://github.com/dontkaiad/nexus-arcana/issues/205
[#206]: https://github.com/dontkaiad/nexus-arcana/issues/206
[#207]: https://github.com/dontkaiad/nexus-arcana/issues/207
[#17]: https://github.com/dontkaiad/nexus-arcana/issues/17
[ADR-0024]: CASES/0024-identity-pk-keeps-notion-id-name.md
[#370]: https://github.com/dontkaiad/nexus-arcana/issues/370
[#372]: https://github.com/dontkaiad/nexus-arcana/issues/372
[#373]: https://github.com/dontkaiad/nexus-arcana/issues/373
[#374]: https://github.com/dontkaiad/nexus-arcana/issues/374
[#376]: https://github.com/dontkaiad/nexus-arcana/issues/376
[#375]: https://github.com/dontkaiad/nexus-arcana/issues/375
[#378]: https://github.com/dontkaiad/nexus-arcana/issues/378
[#379]: https://github.com/dontkaiad/nexus-arcana/issues/379
[#380]: https://github.com/dontkaiad/nexus-arcana/issues/380
[#384]: https://github.com/dontkaiad/nexus-arcana/issues/384
[#385]: https://github.com/dontkaiad/nexus-arcana/issues/385
[#386]: https://github.com/dontkaiad/nexus-arcana/issues/386
