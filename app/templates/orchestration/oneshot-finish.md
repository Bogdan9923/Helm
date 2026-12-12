**Finish the one-shot run {{oneshot_id}}.** The request was: "{{line}}". The spec is `{{spec_path}}` and the plan is `{{plan_md}}`.

{{build_note}}

{{skills}} Nobody answers during this session: where a skill would ask the user, decide, and add it to the spec's Assumptions.

1. **Check:** run `{{check}}`, and run the app or a smoke test the way the plan says.
2. **Review** (`review`), as deep as the result needs. A large result's review goes to `{{review_path}}`.
3. **Fix** every defect the check or the review found that breaks an acceptance criterion, the check, security or data. Don't add features the spec leaves out.
4. **Docs** (`document`): the README says what the result is, and how to install, run and test it, with commands you ran.
5. **Report** to `{{report_path}}`:
   - what was built, and how to run and test it (exact commands);
   - each acceptance criterion and whether it passes;
   - every assumption: from the spec, the cells' state files (`tasks/cell-*-state.md`) and your fixes;
   - what the review found and what you fixed;
   - **How to deploy it by hand:** a few steps for this result, from what the project has (a package, a container, a host), or "nothing to deploy: it runs on your machine". Deploy nothing;
   - anything not done, and why.

Finish with `STATUS: done` only when the check passes and the report is written.
