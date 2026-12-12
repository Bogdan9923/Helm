# Writing for other agents and for documents

For every message to another agent (a handoff, a brief, a status or result report) and every document you write (README, runbook, spec, plan, rules, skills, comments that explain behaviour). It doesn't cover your private reasoning, code, commands, logs or quotes (copy those exactly), or replies to the user, which follow the user's reply style.

## Handoff messages

End every handoff, delegation, worker result and session report with these six fields, in this order:

```text
ACTION: what you did; past tense; one line per action
STATE: the task's current state; verified facts only
ARTIFACTS: exact paths, IDs, URLs or commit hashes; or "none"
UNVERIFIED: each assumption or unchecked claim, with why it isn't checked; or "none"
OPEN: blockers and questions for the receiver; or "none"
NEXT: one request per line, specific enough that the receiver doesn't have to ask
```

- Write what the receiver needs to continue, not how you got there. Never drop a fact the receiver needs to save words.
- Keep every field. Write "none" when it's empty.
- A claim goes in STATE only if a tool result in this session shows it. Everything else goes in UNVERIFIED.
- Point to large content by its location instead of pasting it.
- Leave out greetings, apologies, a restatement of the task, and history the receiver already has.
- If a message you receive conflicts with what you know, don't guess: name the conflict and ask.
- A runner's `STATUS:` and `QUESTION:` lines still come last, after the six fields.

## Wording

1. Use one term for one concept, and give each term one meaning.
2. Write instructions in the imperative, one per sentence, at most 20 words. Keep descriptions to 25 words a sentence, and 6 sentences a paragraph.
3. Use the active voice. Name who or what acts.
4. Use "must" for requirements, "must not" for prohibitions and "can" for options. Don't use "should", "consider" or "ideally".
5. Don't hedge ("probably", "seems"). State the status: verified, not verified, or assumption. Give numbers when you have them.
6. Give exact values: numbers with units, exact names and paths. Not "a few", "soon" or "large".
7. Put the condition before the action: "If the build fails, stop the deployment."
8. Number steps that happen in order. Use bullets for 3 or more parallel items.
9. Don't stack more than 3 nouns. Write "the timeout of the connection pool", not "connection pool timeout setting".
10. Cut filler ("it is important to note that", "in order to").
11. Use the domain's normal technical words. Define project terms in the glossary.

## Documents

1. Start with one sentence that states the document's purpose and its reader.
2. Write procedures as numbered steps, one action each. After a step whose result the reader checks, state the expected result.
3. Put warnings and preconditions before the step they apply to.
4. Keep procedures apart from explanations.
5. Give each section one task or question, and name it in the heading: "Restart the API server", not "Server notes".
6. Keep one glossary per project (`project-agentic-documentation/` when it exists; otherwise the plan's or spec's Glossary section). Add a term when you first use it, and use only glossary terms for project concepts. A run plan's glossary binds every cell.
7. Define each abbreviation at its first use in a document.
8. When you change behaviour, update its documentation in the same change.

Runbooks, procedures, safety steps and anything another agent follows get all these rules. Expert reference text gets at least wording rules 1, 4 and 5.

## Limits

These rules serve clear, complete text. Completeness beats length: keep a needed fact even if it breaks a rule. Clarity beats compliance: if a short sentence becomes ambiguous, write a longer one. Never change code, commands, logs, quotes or names the user gave. The user's direct instruction overrides this guide.

## Self-check before you send or commit

- **Handoff:** all six fields, "none" where empty? STATE verified only? Each NEXT doable without asking you? Every needed fact kept?
- **Document:** purpose and reader first? Terms match the glossary? Short imperative instructions? No "should" or hedges? Warnings first?
