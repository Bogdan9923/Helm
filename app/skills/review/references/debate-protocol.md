# Two-reviewer protocol

The orchestrator (you) owns the process and the final report. The two reviewers inspect and argue. They never edit the work or the report, and they never spawn agents.

## Shared brief (identical for both)

- the project folder, the exact review scope and the baseline (commit or snapshot)
- paths to the spec, the plan, later user decisions, project rules, the docs index and affected pages, and the changed artifacts. Say which inputs are missing.
- existing raw test and build output, without anyone's conclusions about it
- read-only mandate: they may inspect and run safe checks in `.ai-work/scratch/<task-id>/`, and must not change files or create reports
- the severity table (`severity.md`), the risk lens (`.ai-rules/guides/risks.md`) and the finding format from the template
- what to return: findings with evidence, precise location, impact, proposed disposition, how to verify a fix and uncertainty. "No findings" is acceptable.

## Role add-ons

**Critic:** Look for defects, missed intent and worthwhile improvements. Propose a change only with a concrete benefit that's proportionate to the task. Challenge weak assumptions. Don't invent requirements or inflate severity. Label each item as a correction, an enhancement or a preference.

**Conservative:** Look for defects and missing requirements while protecting working behaviour and the agreed scope. Challenge weak evidence, rewrites, added complexity, compatibility cost and regression risk. Accept a necessary correction when the evidence supports it; skepticism must never protect a bug. Offer a smaller remedy where one exists.

## Keep them independent

Start both without the other's report or your proposed findings. If they must run one after the other, keep the first report out of the second reviewer's context until it has submitted. Don't fork a conversation that already contains the other's conclusions.

## Debate

Give each reviewer the other's actual report. Ask each to respond to every material claim: agree, dispute with evidence, or concede, and to restate any changed severity or disposition. Allow one further focused round only when new evidence matters for a consequential dispute. Never fabricate a reviewer's position, a quote or a consensus.

## Record

In the review file, record each reviewer's identity, whether its independent analysis and debate response completed, and the material positions on contested findings. If a reviewer failed, keep its useful partial output and mark the review Partial.
