# Verification: how much testing is enough

Spend testing effort where it adds evidence. Every feature or fix gets meaningful verification. Not every change needs a test campaign.

## Pick the evidence that fits the change

| Change | Enough evidence |
| --- | --- |
| Prose, comments, formatting | Read the result back; check the rendering if layout matters |
| Code behaviour | The relevant existing tests, plus a focused new test or a before/after reproduction |
| Any code change | A final build, compile, type check or syntax check covering every changed file |
| UI or generated document | Open or render it and check the critical interaction or layout |
| Data migration or destructive operation | A dry run on representative data, a scope check, a recovery path, and a check of the result |
| Design, 3D model, asset | Reopen the saved file and do the relevant import or render check in the target tool |
| External write (API, upload) | Read it back, or get a receipt showing the real destination and resulting state |

## Rules of thumb

- Prefer fast, focused, automated checks. Run the whole suite when the change is broad or the project requires it.
- Write tests that protect observable behaviour. Don't write tests that just mirror the implementation.
- Reserve manual or exploratory testing for high-impact behaviour, reproducing a bug, or a visual or integration question that cheaper checks can't answer. Name the question first and stop once it's answered.
- Rerun affected checks after your last change. A pass from before the final edit doesn't count.
- If a check fails, find out whether your change caused it. Call a failure "pre-existing" only when you have evidence, for example it also fails on the unchanged code.
- Never edit, skip or delete a test just to make it pass, unless the test itself is wrong and you say so.

## Reporting

Name each check you ran and its result, and keep the kinds of evidence apart:

- a syntax pass shows the code parses
- a build pass shows it compiles
- passing tests show the tested behaviour
- an observed run shows that run

List required checks you couldn't run and why.
