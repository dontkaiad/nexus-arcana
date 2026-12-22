# ADR-0059: Domain ownership of memory — the core answers for everything, each domain keeps its own

- **Status:** Accepted
- **Relates to:** ADR-0057 (clients leave the monorepo), ADR-0058 (the memory model), ADR-0033 (cats read API),
  ADR-0045 and ADR-0055 (the Atelier and appearance routing), ADR-0040 (MCP practice), epic #377 (harness), epic #418,
  ADR-0063 (modules on the Today screen)
- **Epic:** #418

## Context

The owner runs several apps, each with a domain of its own: practice (Arcana), appearance and wardrobe (the Atelier),
work and job search (the job-hunter agent), cats (the cat app), and more will come. Core memory today holds facts of all
of these domains next to the facts that belong to no app: food, health, ADHD, relationships, people, how to talk to the
owner. A check of the live memory found, for example, hair-care products and a style profile stored as memory facts while
the Atelier already has a style profile (ADR-0055 already routes new appearance facts there); career history and skills
stored as memory facts while the job search lives in its own app; descriptions of the apps themselves stored as facts.

ADR-0058 builds a taxonomy of topics and sections. Without a rule of ownership the core would grow a second copy of every
domain, and every new app would have to fight the core for its data.

## Decision

1. **One home per domain.** A domain app owns the facts of its domain: Arcana — practice; the Atelier — appearance,
   wardrobe, care; the job-hunter agent — work history, skills, job search; the cat app — cats. Core memory owns what
   belongs to no app: the owner (food, health, ADHD, relationships, home, interests, money notes, character and history,
   projects and brand, communication rules) and people.
2. **The core still answers for everything.** A table `domains` (code, name, owner: `core` or an external app, read API,
   write API, status `live | pending`) and `memory_topics.domain_id`. The core API (ADR-0058, section 11) federates:
   - `bootstrap()` returns the owner's card, the communication rules, and a short summary from every live domain
     (its summary endpoint);
   - `search()` searches core memory and, for topics owned by a domain, calls that domain's read API;
   - `write()` sends a fact of a domain topic to that domain's write API (as a proposal there when the domain asks for
     review). An agent never has to know which app owns what.
3. **Hand-over, not a big bang.** A domain whose write API is not live yet is `pending`: its facts stay in core memory,
   marked with the domain, and move when the domain goes `live`. Each move is a step of that domain's own work (ADR-0057
   for Arcana and the Atelier; the job-hunter agent and the cat app in their repositories): an import on the domain side,
   a dry run, the owner's «go apply», then the core copies are archived with a pointer.
4. **What is not a fact at all.** A description of how the owner's own apps work («X is a CRM for …») is documentation,
   not memory: the cleanup proposes to reject it. A rule about where things go («practice tasks go to Arcana») is a
   communication rule and lives in that topic.
5. **People stay in the core.** A domain refers to a person by the core subject id (ADR-0058, section 8). A domain keeps its
   own data about a person (a practice client's case, a cat's relations to people) but not the person.
6. **A new app** is a row in `domains`, its topics, a token and two endpoints (read, write, plus a summary). The core does
   not change.

## Alternatives rejected

- **Core memory holds everything, apps read from it.** Two writers for one domain (the app and the memory) and two copies
  of the truth; ADR-0055 already had to route appearance facts away from memory for this reason.
- **Each app is fully separate and agents ask each app.** Every agent would need every token and to know the owner's apps;
  the harness exists to hide that.
- **Move every domain's facts now.** The job-hunter agent and the cat app have no write API for these facts yet; a move
  now would lose them or create a second store in a hurry.

## Consequences

- The taxonomy of ADR-0058 has topics of two kinds: core topics (stored here) and domain topics (routed). The cleanup
  (#424) files domain facts under their domain and proposes the hand-over instead of consolidating them here.
- `bootstrap` and `search` depend on the domains' APIs; a domain that does not answer is skipped with a note, never an
  error for the agent.
- Each domain needs a read API, a write API and a summary endpoint; for pending domains this is work in their own
  repositories.
