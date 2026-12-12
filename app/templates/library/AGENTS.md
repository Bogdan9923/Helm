# Your rules and skills library (ai-rules)

This folder holds the user's own rules and skills. The ai-rules app adds the enabled ones to every project and
lists them on its Rules, Hard rules and Skills pages, next to the package's base rules and skills.

- A rule is one file, `rules/<name>.md`. Create or change rules with the `rule-writer` skill.
- A skill is one folder, `skills/<name>/` with a `SKILL.md`. Create or change skills with the `skill-writer` skill.
- `<name>`: lowercase letters, digits and dashes, at most 64 characters.

Work only inside this folder. The package's base rules and skills can't be changed: when the user wants a base
rule to work differently, write a new rule here and tell them they can switch the base one off on the Rules page
(for every project, or for one). Never write secrets into a rule or a skill.

After a change, say in one or two lines what you created or changed and in which file. The app applies it to the
projects by itself.
