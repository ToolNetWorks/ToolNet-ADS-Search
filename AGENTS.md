# Instructions for AI Coding Agents

Before implementation, read **`AGENTS.md`**, **`ARCHITECTURE.md`** and **`MASTER_PLAN.md`**. Treat `MASTER_PLAN.md` as the scope/status authority and architecture as the dependency/layout authority.

## Scope and safety

- Perform only the assigned TASK and comply strictly with the standardized architecture in `ARCHITECTURE.md`. Every subsequent task must follow these structural boundaries.
- Place every new module in the appropriate directory and owning business domain. Do not silently expand scope, create parallel structures, duplicate files, concentrate all logic into a single file, or rewrite a module that already works. Do not create unnecessary files, empty directories, or placeholder service modules.
- Maintain strict boundaries between Backend (`backend/`), Customer Frontend (`frontend/`), and Admin (`admin/`): frontend and admin clients must not access the database directly or duplicate backend business rules. Do not deploy, implement customer/admin interfaces, or split the monolith into microservices unless the assigned TASK explicitly requires it.
- Check `git status` before editing and after work. Preserve existing and uncommitted user changes; never reset, checkout, clean, or overwrite unrelated work. Use `git mv` for real file moves.
- Do not modify the ToolNet ADS API repository. In ADS Search, do not call ToolzerHub/RapidAPI directly; ADS traffic goes through the approved Gateway client. Do not call AI, live ads/provider APIs, or consume credits without explicit task authorization.
- Keep DEV tests offline by default. Use mocks/fixtures. Never modify real credentials in `.env`, print secrets, or commit credentials, database URLs, dumps, uploads, caches, logs or runtime outputs.
- Do not lose Neon data. Do not downgrade/reset Neon. Run schema migrations only when explicitly required, after verifying the dedicated ADS Search database and direct endpoint. Do not rerun a migration when the schema is unchanged.

## Architecture and code quality

- Follow `ARCHITECTURE.md`: API, Services, Repositories, Models, Providers, and Workers must keep separate responsibilities (`API → Services → Repositories → DB`; `Services → Providers`; `Workers → Services`). Models must not depend on API/services; repositories must not depend on routes. Providers handle protocols, not customer business rules.
- Reuse existing domain modules and shared contracts. Keep business logic out of routes, models, middleware and workers. Inject sessions/repositories/providers where appropriate; repositories do not commit independently.
- Use one cached Pydantic Settings accessor, preserve existing ENV names, and never add speculative configuration. Do not use `sys.path` hacks.
- Mandatory **Guard Clauses / Early Return**: reject invalid states and failure paths early to keep nesting shallow. Use explicit types, async I/O for async boundaries, structured logging, meaningful exception classes and bounded work. Do not use bare `except`, hardcode secrets/environment configuration, or introduce uncontrolled mutable globals or premature abstractions.
- Keep names descriptive; do not add `temp.py`, `final.py`, `new.py`, `utils2.py`, unrelated experiments or one giant service module.
- Preserve public import/API compatibility during refactors where applicable; document compatibility shims and update package exports/imports.

## Verification and documentation

- Preserve all tests. Add behavior-focused tests only; do not delete or duplicate tests to manipulate results. Keep integration/contract tests offline or local and isolated.
- After source changes, run affected tests and one final full pytest run. Also run scoped Ruff/Mypy, import/circular-dependency and offline startup checks when relevant, `git diff --check`, and a secret/runtime-artifact scan.
- Update the task report and `MASTER_PLAN.md` after each TASK. Preserve the 19 main tasks and all existing v0.3 requirements; report actual outcomes and blockers without claiming unverified completion.
- Review every staged path before committing. Confirm `.env`, secrets, database dumps and runtime files are absent. Check final `git status` before ending.
