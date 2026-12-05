# Skill Forge

A reusable meta-skill for deciding whether a Skill is needed, test-driving its creation, collecting objective and user A/B evaluations, versioning only after explicit user approval, and auto-committing self-evolution changes through a controlled wrapper.

- **Offline deployment demo and migration rehearsal:** [工程交付手册](references/industrial.md)
- **Start here:** [中文说明](README.zh-CN.md)
- **Agent instructions:** [SKILL.md](SKILL.md)
- **References:** `references/`
- **CLI:** `python scripts/forge.py --help`
- **Unit and integration tests:** `python -m unittest discover -s tests -v`
- **Human-in-the-loop agent test scenarios:** [tests/agent-pressure-cases.md](tests/agent-pressure-cases.md)

Requires Python 3.9+; Git is needed for releases and self-evolution. No third-party Python dependencies. No claim of a global guarantee that a writable agent cannot bypass the auto-commit wrapper.

**Status:** candidate package; release only after real-agent evaluation and explicit good-enough feedback.
