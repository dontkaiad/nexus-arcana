# What nothing replaces yet: a proposal for each

Numbers `G…` are those of [CLASSIFIER_REMOVAL.md](CLASSIFIER_REMOVAL.md). **Decided by the owner on 29 December 2026: every row is accepted as proposed, except G28**, which was
changed from «remove» to one line of the agent's prompt.

- **tool**: the agent gets a tool, a field or an operation; the model reads the words, code writes;
- **code**: done with no model call;
- **remove**: the feature goes.

The old way stays until a row is decided and done.

## First: they touch what is already on, or block the next kind

| # | What | Proposal | Why |
|---|---|---|---|
| G22 | «до пятницы», «через полчаса», «20.11», «на выходных» as a deadline | **code** | dates are read by code everywhere; `tasks` is on and these are lost today |
| G14 | a named group and prices of a purchase | **tool** | `lists` is on and drops them today; only the model can tell a group from an item |
| G4 | a fixed line of the budget: add, change, remove | **tool** | blocks `money`: such a phrase reaches the agent and can become a one-off expense |
| G20 | no model, agent off, ceiling, `leave_to_old` | **code** | nothing may be lost: keep in «Не разобрано» and offer the four buttons «покупки, задача, заметка, память» |
| G25 | income from practice; words for Arcana | **code** | money of the practice must never enter the books of Nexus, so it is not left to a model |

## Money

| # | What | Proposal | Why |
|---|---|---|---|
| G8 | fix the last finance record (category, type, sum) | **code** | «это доход» and «измени категорию» are already read by code; older records are edited in the app |
| G11 | «сколько потратила на …» | **tool** | a look at finance with sums counted by code: the question has many forms |
| G30 | a purchase that is a known fixed or one-off line | **code** | match by the name of the line in `money`; weaker than by meaning, with no call |
| G32 | «аренда», «займ» with no sign of income | **code** | such a word asks «расход или доход» by buttons |
| G24 | a task with a sum paid later | **code** | the sum is read by code into the note; done already turns it into an expense |
| G13 | a receipt split by categories in words | **remove** | a photo of a receipt is split; in words each sum is sent apart |
| G31 | «1720 … из них 1425 …» | **remove** | rare, and two plain messages do it |
| G21 | barter as a source | **remove** | rare; the record is a plain expense |
| G33 | points of a game read as money | **code** | a few units added to what code already refuses as a sum |

## Tasks, lists, notes, memory

| # | What | Proposal | Why |
|---|---|---|---|
| G6 | duration and note of a task | **tool** | two more fields of `change`; duration holds the booking slot |
| G7 | share a task with friends | **tool** | an operation of `change` with the question «друг увидит?» |
| G23 | priority of a task | **code** | «срочно», «не горит» are a few words; otherwise «Важно» |
| G5 | status «в работе» | **remove** | a button does it |
| G15 | split a task into subtasks | **tool** | the same tool as a checklist, with the task as its parent |
| G16 | a checklist | **tool** | `add_to_list` cannot name a list; the model reads the items |
| G17 | «осталась 1 пачка» | **tool** | an operation «quantity» of `change` for the inventory |
| G3 | shelf life and place of a medicine | **tool** | fields of `add_to_list` for what is at home |
| G18 | «что есть от головы» | **code** | when no words match, the look gives the model the whole inventory |
| G29 | rules of categories (habits, cats, materials, impulsive) | **code** | the words of habits are already a list in `core/categories`; the same for the rest |
| G19 | «какой у меня шампунь» | **code** | the check is free today; the agent would pay for the same answer |
| G9 | health of a cat | **tool** | `remember` should already do it: a test of the cat app's record comes first |
| G10 | a town the code does not know | **tool** | `set_zone` takes the offset the model names, code checks it |
| G2 | several one-off lines in one message | **tool** | `plan` writes several, as `money` does |
| G1 | «удали все заметки» | **remove** | deleting everything by a phrase is a risk, not a feature |
| G12 | the sum of a group of a list | **remove** | no use without groups; if G14 keeps them, decide again |
| G26 | the list of found notes with pages | **remove** | `/notes` shows the list |
| G27 | «помощь» in words | **remove** | `/help` stays |

## Around the message

| # | What | Proposal | Why |
|---|---|---|---|
| G28 | typos fixed in titles | **prompt** (not «remove») | no separate call: one line says to write a title without plain typos, leaving names, brands and her own words; her full text stays where it is kept |
| G34 | the quoted text of a reply to a bot message | **code** | it goes into the thought as data |
| G35 | collecting messages for the eval | **code** | the inbox calls the same capture, off unless enabled |

In all: 12 tool, 14 code, 9 remove.
