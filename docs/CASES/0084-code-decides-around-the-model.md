# ADR-0084: what code decides around the agent's model: answers and facts that disagree

Status: **accepted**, 31 December 2026, in `main`. Epic #377; builds on [ADR-0075](0075-agent-inside-the-bot.md).
Contracts: [INBOX.md](../specs/INBOX.md), [MEMORY.md](../specs/MEMORY.md). Every example below is invented.

## Context

The kind `questions` was switched on and checked by hand. The model chose its places and words well on average and failed
in ways that repeat. Separately, Memory compared a new fact only with facts of the same section, so two facts that exclude
each other could stand side by side for good.

## The cases

| # | Case | What went wrong | Why |
|---|---|---|---|
| 1 | «что в вишлисте из одежды?» | first «cannot open», later an answer from the purchases | the place searched the words in names only; the map did not say where the wishlist lives |
| 2 | «что приготовить на ужин?» | became a task | a question was refused as a note or a fact, but not as a task |
| 3 | the same question | a list of her own bans in the third person, with the name of an inner place; food in the last line | what code opens for the agent looked like material for the answer; only bans were opened, not tastes |
| 4 | a long list | cut at 20 without a word | the place cut it, the model could not know |
| 5 | «какие записи на этой неделе?», «через неделю» | past days missing, the wrong week | the model counted days, times came in UTC |
| 6 | any question | 7–23 seconds | 7 seconds of waiting for a continuation, and an extra model call to read the allergies |
| 7 | a fact replaces an older one | through the agent it happened without a word, and «объединить?» was lost | the agent dropped what Memory returned |
| 8 | «не ем молоко», months later «обожаю сырники» | both stand, nobody asks | different sections and different words; that one is made of the other is knowledge of the world |

## Decision

**The model picks words and judges meaning. Whatever can be checked or known beforehand is done by code.**

### Answers

1. **A thought that only asks gets no writing tools** (`brain.only_asks`). Not a line in the prompt: the tools are absent
   from the request. A thought with a question and something to do keeps them.
2. **What an answer is known to need is opened before the first call**: how to talk and her allergies and bans for every
   question, her tastes for «что приготовить», the wishlist when it is named (`brain.needed_before_answer`,
   `brain.wants_dishes`, `atelier_map.asked_wishlist`). It is marked as meant for the agent, not for her.
3. **An answer that retells the bans or names an inner place is sent back once** (`brain.retells`). A second one is given
   as it is: a clumsy answer is better than none.
4. **A place never cuts silently**: «показано N из M» (`module_map.Listing`). A word that matches nothing is named and
   the set is still shown.
5. **Days are counted by code** from her words and on her clock (`core/asked_period.py`).
6. **One message that is a finished question waits 2 seconds, not 7.** Several messages in a row still wait for each other.

### Facts that disagree

7. **Inside a section** a new fact meets up to five of the nearest by meaning (cosine from 0.72), not by age: the same → no
   second record; a detail → added; a changed value → the old one goes to history; unsure → a question. An allergy is
   never retired by the model; a plain «не ем» can be, by a newer fact of its own section, with «было: …» and «Вернуть».
8. **Whatever was changed is said**: «было: …», with «Вернуть». «Объединить?» comes in its own message.
9. **A new like is checked against all her allergies and bans**, whatever their section and age
   (`core/memory_clash.py`). The cheap model answers one question: which ban is touched and why. Code decides who is
   compared and what may happen; only the owner's button changes anything.

What it looks like on case 8. The fact is written and answered as usual, then:

> 🤔 Не сходится.
> Новое: обожаю сырники
> Записано раньше: не ем молоко
> В сырниках творог. Как правильно?

| Button | Result |
|---|---|
| Это исключение | the ban becomes «не ем молоко (исключение: обожаю сырники)», so every later answer sees it |
| Это уже ем | the ban stops being current; can be undone |
| Оставить как есть | both stay |

- **An allergy has no button.** It is only named, and an old button cannot change it either.
- **A record with several bans** («молоко, редис и изюм») has no «Это уже ем»: one like must not lift the others.
- The check runs after the write and the reply. When it fails, nothing is lost and nothing is said.

## Alternatives rejected

- **More rules in the prompt.** The prompt already said to answer questions; it did not hold. Every rule is paid for in
  every request and guarantees nothing.
- **A stronger model.** Cases 1, 4, 5 and 7 are not the model's mistakes. The model is changed by evals.
- **Comparing a new fact with all of Memory.** Costly and noisy; only bans are dangerous to miss.
- **Matching ingredients by a word list.** It would always be incomplete and would look like a guarantee.
- **Letting the model settle a clash.** A wrong guess about an allergy is not worth a saved tap.

## Consequences and limits

- What is made of what is known by the model, not by code: the obvious is expected to be caught, a rare recipe may be
  missed. **Silence is not a proof that the food is safe.**
- «Обожаю X» does not say that X is food, so nearly every new like of hers is one short call of the cheap model.
- The check covers the owner's own facts, not those of other people or cats, and not the import.
- `only_asks` and `retells` are word patterns. When `only_asks` does not recognise a question, the writing tools stay.
- Tests use given answers of the model. The wishlist and the dinner were checked by hand on the live bot; the question of
  case 8 was not yet.
- Not solved: a new task that looks like an existing one is written without a word (#817).

## Where it is tested

`tests/test_agent_looks.py`, `tests/test_agent_brain.py`, `tests/test_agent_facts.py`, `tests/test_memory_clash.py`.
