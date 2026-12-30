# Milestone 1B — Step 1B.3: Security, Triage Rules & Business Services

| Doc | Topic |
|---|---|
| [01_jwt_argon2_and_rbac_abac.md](./01_jwt_argon2_and_rbac_abac.md) | Argon2id, JWT, `jti` revocation, RBAC + ABAC |
| [02_polymorphic_triage_rule_engine.md](./02_polymorphic_triage_rule_engine.md) | Strategy/CoR rules, fingerprint cache |
| [03_solid_services_and_uow_flow.md](./03_solid_services_and_uow_flow.md) | `DispatchService` flow, executor offload |

## Architecture
```text
src/fleetpulse/services/
├── __init__.py              # re-exports
├── jwt_auth_service.py      # JwtAuthService (TokenVerifier)
├── auth_policy.py           # AuthorizationPolicy (RBAC + ABAC)
├── triage_rules.py          # TriageRule + 4 rules + TriageRuleEngine
├── dispatch_service.py      # DispatchService
└── optimization_service.py  # OptimizationService
tests/unit/services/
├── test_auth_and_policy.py
├── test_triage_rules.py
└── test_dispatch_and_optimization_service.py
```
`dsa_core/` untouched.

## Design notes / deviations
- `triage_rules.py` holds the Protocol, 4 rules and the engine in one file, as specified (deviates from strict 1-class-per-file).
- Extra helpers beyond the spec: `JwtAuthService.extract_jti` / `verify_active_token` (revocation needs the `jti`, and `AuthenticatedUser` carries none); `default_rules()`.
- Services import `schemas` DTOs (the spec requires `CreateParcelRequest`, etc.) — pure Pydantic, no HTTP.
- `get_parcel` returns `None` for missing IDs (spec); routers should avoid distinguishing missing vs forbidden.
- Commit/after-commit ordering caveat: see doc 03.

## Quality Gate
```text
$ uv run ruff check . && uv run ruff format --check . && uv run mypy src tests && uv run pytest -v
All checks passed!
87 files already formatted
Success: no issues found in 72 source files
============================= 324 passed in 1.98s ==============================
```
