# 02 — Polymorphic Triage Rule Engine

Source: `services/triage_rules.py`.

## Pattern
`TriageRule` is a `runtime_checkable` Protocol (`matches` / `evaluate`). Each rule is a Strategy; `TriageRuleEngine` walks them as a Chain of Responsibility — first match wins. Adding a rule = adding a class and listing it in the chain (Open/Closed); there is no `if/elif` monolith. `DeterministicFallbackRule` always matches, so triage can never fail.

Order: Monsoon → SLA → Backlog → Fallback. A "flood causing depot backlog" report resolves to `SOP-SL-MONSOON-01` (most severe first).

## Why a \$0.00 rule engine in front of LangGraph
Most incidents in Sri Lanka ops are repeats of a few classes (weather, SLA, depot load). Rules answer in microseconds, deterministically, with auditable SOP citations and zero token cost. The LLM/LangGraph path is reserved for what the rules call "fallback" — and the fallback flag (`used_fallback_rule=True`) is exactly the signal for escalation. It also gives an outage-proof floor if the LLM provider is down.

## Fingerprint caching
Key = `triage:fp:` + SHA-256 of `zone_id \x1f normalized_description \x1f severity`. Normalization (lowercase, collapsed whitespace) makes trivial variations collide; the `\x1f` separator prevents field-concatenation collisions. Cache hit → `model_validate_json`, no rules run. A corrupt cached value is ignored and overwritten (cache poisoning is not fatal). TTL defaults to 900 s.

## Interview points
Strategy vs CoR; Protocols vs ABCs (structural typing, no inheritance); why the cache key must include the zone; why authorization (`authorize_triage`) runs *before* the engine so unauthorised callers never spend budget.
