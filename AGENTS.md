# Repository instructions for Codex

Read `CODEX_TASK.md` before making changes.

This repository is a sanitized development copy. Real API credentials are intentionally absent. Never add secrets or a populated `.env` to source control.

For this mission, prioritize stabilization, architecture, reliability and regression testing over new features.

## Agent skills

Reviewed skills from the open skills directory (skills.sh) live in `.claude/skills/`, pinned in `skills-lock.json`. Before adding one, read every file in it: skills run with full agent permissions. Add skills to this project with `npx skills add <owner/repo> --skill <name> --agent claude-code -y` (not `-g`: cloud sessions are temporary) and commit them.
