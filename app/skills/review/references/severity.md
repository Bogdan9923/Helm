# Severity

| Severity | Meaning | Usual route |
| --- | --- | --- |
| **Critical** | Breaks an essential workflow: the build or start fails, the core output is unusable, or data is destroyed in normal use | fix or plan |
| **High** | A serious correctness, acceptance, security, compatibility or integration defect; a workaround may exist | fix or plan |
| **Medium** | A bounded defect or requirement gap, or a useful improvement with a concrete benefit | fix meaningful defects; minor ones and improvements are the user's decision |
| **Low** | A convention deviation with negligible effect on behaviour. Cite the convention; taste isn't enough | user decision |

Judge by impact, not file type: a naming error that breaks loading is not Low.

Keep four things separate for every finding:
- **severity** (the table above);
- **type:** defect, improvement or convention;
- **confidence:** confirmed, likely or suspected;
- **route:** fix, plan, debug, user decision or rejected.
