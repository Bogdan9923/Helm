**The release step of the one-shot run {{oneshot_id}}.** The work is built and checked. The user asked for: {{wanted}}. The report is `{{report_path}}`; its "How to deploy it by hand" section is a starting point.

{{skills}} Nobody answers during this session: where a skill would ask the user, decide, and say what you decided.

- **Ship** (if asked): prepare the release with `ship`. The release notes and the checklist go to `{{release_path}}`; the version and the changelog go in the project's own files. Commit, tag and push nothing: the user does that.
- **Deploy instructions** (if asked): write the runbook with `deploy`, where the skill says. Run nothing that deploys, migrates shared data or changes a live environment.

End with what you wrote and the exact commands the user runs next, then `STATUS: done`.
