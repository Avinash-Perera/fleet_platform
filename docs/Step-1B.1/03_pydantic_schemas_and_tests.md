# 3. Strict Pydantic v2 DTO Schemas & Red-Team Tests

Covers [`_common.py`](../../src/fleetpulse/schemas/_common.py), [`auth_schema.py`](../../src/fleetpulse/schemas/auth_schema.py), [`dispatch_schema.py`](../../src/fleetpulse/schemas/dispatch_schema.py), [`optimize_schema.py`](../../src/fleetpulse/schemas/optimize_schema.py), [`triage_schema.py`](../../src/fleetpulse/schemas/triage_schema.py), [`schemas/__init__.py`](../../src/fleetpulse/schemas/__init__.py), and [`test_schemas_and_config.py`](../../tests/unit/schemas/test_schemas_and_config.py).

---

## 1. Shared Config & Constrained Types (`src/fleetpulse/schemas/_common.py`)

```python
REQUEST_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)
RESPONSE_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)
```

| Type Alias | Definition | Defends Against |
|---|---|---|
| `NonBlankStr` | `Annotated[str, Field(min_length=1, max_length=256)]` | Empty strings and `"   "` (stripped first by `str_strip_whitespace=True`, then rejected by `min_length=1`) |
| `AwareDatetime` | `Annotated[datetime, AfterValidator(_require_aware)]` | Naive datetimes lacking `tzinfo`/`utcoffset()` causing Sri Lanka (`+05:30`) vs `UTC` SLA drift |
| `PositiveWeightKg` | `Annotated[float, Field(gt=0, allow_inf_nan=False)]` | Zero/negative weights and IEEE-754 `NaN`/`Inf` poisoning knapsack DP |
| `FeeDecimal` | `Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]` | Float rounding drift (`0.1 + 0.2 != 0.3`), negative fees, and `Decimal("NaN")` |
| `Priority` | `Annotated[int, Field(ge=1, le=5)]` | Out-of-range priority levels |
| `CurrencyCode` | `Annotated[str, Field(pattern=r"^[A-Z]{3}$")]` | Lowercase (`"lkr"`), wrong length (`"LK"`, `"LKRR"`), digits (`"L1R"`) |

### Why `extra="forbid"` Matters (SSE Talking Point)
By default, Pydantic ignores unknown JSON keys. With `extra="forbid"`, any unexpected field (e.g., `{"is_admin": true}` or a client typo like `{"parcle_id": "P-1"}`) fails immediately with `422 Unprocessable Entity`, blocking mass-assignment probes and silent data loss.

---

## 2. Resource DTO Modules (1 Resource per File)

### `auth_schema.py`
- **`LoginRequest`**: `username: NonBlankStr`, `password: SecretStr = Field(min_length=1, max_length=1024)`. Using `SecretStr` masks the password in `repr()` and tracebacks.
- **`TokenResponse`**: `access_token: NonBlankStr`, `token_type: Literal["bearer"] = "bearer"`, `expires_in: int = Field(gt=0)`.
- **`UserPrincipalResponse`**: `user_id`, `role: UserRole`, `assigned_zones: list[str]`, `scopes: list[str]`, plus `@classmethod from_domain(cls, user: AuthenticatedUser)` which converts `frozenset`s to sorted `list[str]` for deterministic JSON output.

### `dispatch_schema.py`
- **`CreateParcelRequest`**: `parcel_id`, `zone_id`, `weight_kg`, `delivery_fee`, `sla_deadline`, `priority = 1`, `currency = "LKR"`.
- **`ClaimParcelRequest`**: `driver_id: NonBlankStr`.
- **`ParcelResponse`**: Mirrors parcel fields with `@classmethod from_domain(cls, parcel: Parcel)` for clean Domain → DTO conversion.
- **`DispatchWsEvent`**: `event_type`, `zone_id`, `parcel_id | None`, `driver_id | None`, `occurred_at: AwareDatetime`, `payload: dict[str, Any]` for Redis Pub/Sub → WebSocket fan-out.

### `optimize_schema.py`
- **`PayloadOptimizeRequest`**: `zone_id: NonBlankStr`, `max_capacity_kg: PositiveWeightKg`, `weight_scale: int = Field(default=10, gt=0, le=1000)`.
- **`PayloadOptimizeResponse`**: `selected_parcel_ids: list[str]`, `total_revenue: FeeDecimal`, `total_weight_kg: float = Field(ge=0, allow_inf_nan=False)`, `currency: CurrencyCode = "LKR"`.

### `triage_schema.py`
- **`IncidentSeverity(StrEnum)`**: `low`, `medium`, `high`, `critical`.
- **`IncidentTriageRequest`**: `description: str = Field(min_length=1, max_length=8000)`, `zone_id | None`, `parcel_id | None`, `reported_severity: IncidentSeverity | None`.
- **`TriageReportResponse`**: `severity: IncidentSeverity`, `summary: NonBlankStr`, `cited_sop_ids: list[str]`, `recommended_actions: list[str]`, `used_fallback_rule: bool = False`.

---

## 3. Red-Team Unit Tests (`tests/unit/schemas/test_schemas_and_config.py`)

Verified behaviors:
1. **Mass-assignment rejection**: Parametrized across all 5 request models with `{"is_admin": True}`.
2. **Whitespace & blank strings**: `"   "` and `""` rejected; `"  P-9  "` stripped to `"P-9"`.
3. **Numeric & financial boundaries**: `0`, `-1.5`, `NaN`, `Inf` rejected for `weight_kg`; `"-0.01"`, `"NaN"`, `"Infinity"` rejected for `delivery_fee`; `"0"` and `"0.10"` preserve exact `Decimal`.
4. **Domain invariants**: `priority` outside `1..5`, invalid `currency` codes, and naive `datetime` strings/objects rejected.
5. **Secret masking**: `LoginRequest` password does not appear in `repr(req)`.
6. **Domain round-trip**: `ParcelResponse.from_domain(parcel)` → JSON → `ParcelResponse` → `Parcel` equals original `Parcel`.
7. **Auth domain contracts**: `AuthenticatedUser` `FrozenInstanceError` on mutation, hashability in sets, blank `user_id`/zone and invalid `role` rejection, `TokenVerifier` runtime protocol check, and exception hierarchy.
8. **12-Factor `Settings`**: `monkeypatch` env overrides, invalid `FLEETPULSE_RATE_LIMIT_REQUESTS=0` rejection, and `get_settings()` cache identity check.

