# Reviewer before merge

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

## Reviewer before merge

`.claude/agents/pr-reviewer.md` (a sub-agent that reads the PR in a clean context: the issue, the ADR, the diff and the callers, not the author's report; it only reads) is **mandatory** for a PR that has a migration,
changes who may see data, moves data with a script, or touches money. For anything else do not run it: it spends subscription limits. It answers the owner in at most five lines
(merge or not, what will break, what she decides) and gives the author the file, the line and the scenario of each finding; a remark without a scenario is not a finding. A PR is merged
when it says «можно сливать» and CI is green; remarks are fixed and it is run again. It is not run in CI or on the VPS (see [deploy](deploy.md)).

**At most two rounds per PR.** The first round, the fixes, the second round. If the second round still has remarks, the author stops and asks the owner
(what is left, what it would cost, merge as it is or go on): no third round on her own. A counter or a check that can never be a proof (a text guard, a
ratchet) is told so in the brief, and a blind spot the spec already names is not a finding.
