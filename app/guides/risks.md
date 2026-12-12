# Risk lens

One list for `plan` (risk check), `review` (the reviewers' brief) and release checks. Go through it for the change in front of you and record only what is real for it, as `R-01`…, each with its mitigation or the step that removes it. "None found" is a valid result; a risk invented to fill the list isn't.

| Area | Ask |
| --- | --- |
| **Input** | Can outside input reach this unchecked: size, type, encoding, path, injection into a query, a command or markup? |
| **Access** | Who may do this, and where is that enforced? Can one user reach another's data? |
| **Secrets** | Does a credential, a token or personal data end up in code, logs, errors, URLs or the repository? |
| **Data** | Can this lose, duplicate or corrupt stored data? Is a migration reversible, and safe to run twice? |
| **Privacy** | Is new personal data collected, kept longer or sent somewhere new? |
| **Failure** | What happens halfway: a timeout, a retry, a crash between two writes, two requests at once? |
| **Compatibility** | Does a public contract, a stored format or an older client break? |
| **Performance** | A call inside a loop, an unbounded list, a hot path that got slower? |
| **Dependencies** | A new one: is it maintained, licensed for this use, and needed? |
| **Operations** | New configuration? Can the change be seen working, turned off and rolled back? |
