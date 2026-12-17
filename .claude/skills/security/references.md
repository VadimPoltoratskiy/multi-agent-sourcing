# Security Skill: references

Sources behind this skill, limited to what applies to contact_search (FastAPI, pymongo async,
MongoDB Atlas Search / Vector Search, OpenAI via LangChain, static vanilla-JS UI).

---

## OWASP

- **OWASP Top 10:2025**: https://owasp.org/Top10/2025/en/
  - A03 is now "Software Supply Chain Failures"; A10 "Mishandling of Exceptional Conditions" is new;
    Broken Access Control stays #1.
- **OWASP Top 10 for LLM Applications**: https://genai.owasp.org/llm-top-10/
  (project page: https://owasp.org/www-project-top-10-for-large-language-model-applications/).
  Most relevant here: LLM01 Prompt Injection, LLM02 Sensitive Information Disclosure,
  LLM05 Improper Output Handling, LLM06 Excessive Agency, LLM10 Unbounded Consumption.
- **ASVS 5.0**: https://owasp.org/www-project-application-security-verification-standard/

### Cheat sheets

- Injection Prevention: https://cheatsheetseries.owasp.org/cheatsheets/Injection_Prevention_Cheat_Sheet.html
- LLM Prompt Injection Prevention: https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html
- Authorization: https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html
- Input Validation: https://cheatsheetseries.owasp.org/cheatsheets/Input_Validation_Cheat_Sheet.html
- XSS Prevention: https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html
- DOM-based XSS Prevention: https://cheatsheetseries.owasp.org/cheatsheets/DOM_based_XSS_Prevention_Cheat_Sheet.html
- Secrets Management: https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html
- Logging: https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html
- Error Handling: https://cheatsheetseries.owasp.org/cheatsheets/Error_Handling_Cheat_Sheet.html
- REST Security: https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html

---

## Stack documentation

### FastAPI / Pydantic
- FastAPI security tutorial: https://fastapi.tiangolo.com/tutorial/security/
- Pydantic strict mode: https://docs.pydantic.dev/latest/concepts/strict_mode/
- Pydantic settings (`SecretStr`, env sources): https://docs.pydantic.dev/latest/concepts/pydantic_settings/

### MongoDB
- Security checklist: https://www.mongodb.com/docs/manual/administration/security-checklist/
- How MongoDB addresses query injection: https://www.mongodb.com/docs/manual/faq/fundamentals/
- `$vectorSearch` stage (pre-filter syntax): https://www.mongodb.com/docs/atlas/atlas-vector-search/vector-search-stage/
- Atlas Search `compound` (`filter` clause): https://www.mongodb.com/docs/atlas/atlas-search/compound/
- PyMongo documentation: https://pymongo.readthedocs.io/

### LLM providers and prompt injection
- OpenAI safety best practices: https://platform.openai.com/docs/guides/safety-best-practices
- Simon Willison, prompt injection series: https://simonwillison.net/series/prompt-injection/

### Browser
- Content Security Policy (MDN): https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP
- `Node.textContent` (MDN): https://developer.mozilla.org/en-US/docs/Web/API/Node/textContent

### Python
- `hmac.compare_digest`: https://docs.python.org/3/library/hmac.html#hmac.compare_digest
- `secrets` module: https://docs.python.org/3/library/secrets.html

### Tooling
- uv (lockfile, `uv sync --locked`): https://docs.astral.sh/uv/
- pip-audit: https://github.com/pypa/pip-audit
- pytest-socket: https://github.com/miketheman/pytest-socket

---

## Review approach

- **Sentry security-review skill** (confidence-based reporting, trace data flow before
  flagging): https://github.com/getsentry/skills
- **Trail of Bits skills** (insecure defaults, differential review, sharp edges):
  https://github.com/trailofbits/skills
- **Snyk on agent skills**: prompt injection was found in a large share of published skills;
  review any third-party SKILL.md before installing:
  https://snyk.io/articles/top-claude-skills-cybersecurity-hacking-vulnerability-scanning/
- **Claude Code security documentation**: https://code.claude.com/docs/en/security

---

## Agent tooling CVEs (why `.claude/` settings are reviewed like code)

| CVE | Component | Impact |
|---|---|---|
| CVE-2025-59536 | Claude Code | Project code executing before trust dialog |
| CVE-2026-21852 | Claude Code | API traffic redirect via `ANTHROPIC_BASE_URL` |
| CVE-2025-54135 | Cursor (CurXecute) | MCP config rewrite via malicious Slack messages |

---

*Review these references when the stack or the OWASP lists change.*
