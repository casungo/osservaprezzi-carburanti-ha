# Project instructions

## Changelog and release notes

- Write `CHANGELOG.md` and GitHub release notes in plain, clear **Italian**.
- Target audience: non-technical Home Assistant users reading update notes in HACS or Marketplace.
- Describe only user-facing changes, visible improvements, fixes, and breaking changes affecting automations or templates.
- Do not include internal code identifiers (classes, functions, modules, file paths), test/coverage numbers, linter/CI changes, or benchmark metrics.
- If a change is purely internal or technical with no user-facing effect, omit it from `CHANGELOG.md` and release notes.
- Keep version headings in `## [<version>] - YYYY-MM-DD` format so `scripts/release_guard.py` and `.github/workflows/release.yml` continue to match them.
- Do not include the version number or tag in the GitHub release title (it is already displayed by GitHub and Home Assistant).
