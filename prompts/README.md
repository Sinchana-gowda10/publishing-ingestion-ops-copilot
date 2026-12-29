# Prompts

`active.json` names the version in use. Old versions stay here so changes can be compared. All tuning used the dev set only.

| Prompt | Version | What changed and why |
|---|---|---|
| diagnose | v1 | First version: categories, evidence rules, escalation policy, warning about untrusted text. |
| diagnose | v2 | Checks the config age first and adds two examples. v1 blamed a `KeyError: 'min_cover'` on the cover image. |
| diagnose | v3 | The HTTP number alone decides between 429 and 5xx, and quotes run to the end of the line. v2 called an HTTP 503 a rate limit. |
| triage | v1 | Picks tools by topic. |
| triage | v2 | Picks one tool by the words in the error. v1 looked up `127.0.0.1` in DNS for an HTTP error. |
| kb | v1 | Article from one incident's facts only. |
| reply | v1 | Message to the author without internal details. |
