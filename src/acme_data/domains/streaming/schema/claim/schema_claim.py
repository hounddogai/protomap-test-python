"""Schema claims: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.variance.consumer_lag_digest import classify_consumer_lag_digest
from acme_data.domains.streaming.consumer_lag.variance.legacy_consumer_lag_variance import LegacyConsumerLagVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaClaimStatus(StrEnum):
    """Where a schema claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaClaim:
    """A schema claim as the schema team keeps it."""

    code: str
    title: str
    budget: float
    capacity: int
    batch_size: int
    category: str
    visible: bool
    revision: int
    weight: float
    schema_version: int
    retries: int
    status: SchemaClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaClaimStatus) -> bool:
        match self.status:
            case SchemaClaimStatus.DRAFT:
                match next_:
                    case SchemaClaimStatus.PENDING | SchemaClaimStatus.CLOSED:
                        return True
                return False
            case SchemaClaimStatus.PENDING:
                match next_:
                    case SchemaClaimStatus.SUSPENDED | SchemaClaimStatus.CLOSED:
                        return True
                return False
            case SchemaClaimStatus.ACTIVE:
                return next_ == SchemaClaimStatus.SUSPENDED or next_ == SchemaClaimStatus.CLOSED
            case SchemaClaimStatus.SUSPENDED:
                return next_ == SchemaClaimStatus.CLOSED
        return False

    def move_to(self, next_: SchemaClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'schema claim'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) * float(self.schema_version), 2)

    def copy(self) -> SchemaClaim:
        return SchemaClaim(
            code=self.code,
            title=self.title,
            budget=self.budget,
            capacity=self.capacity,
            batch_size=self.batch_size,
            category=self.category,
            visible=self.visible,
            revision=self.revision,
            weight=self.weight,
            schema_version=self.schema_version,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_schema_claim(code: str, title: str) -> SchemaClaim:
    """Starts a schema claim in status draft."""
    return SchemaClaim(
        code=code,
        title=title,
        budget=0.0,
        capacity=0,
        batch_size=0,
        category="",
        visible=False,
        revision=0,
        weight=0.0,
        schema_version=0,
        retries=0,
        status=SchemaClaimStatus.DRAFT,
    )


class SchemaClaimRule(Protocol):
    """A rule a schema claim must pass. Check returns its problems, or none."""

    def check(self, item: SchemaClaim) -> list[str]: ...


@dataclass
class SchemaClaimCodePrefixRule:
    prefix: str

    def check(self, item: SchemaClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SchemaClaim) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaClaimBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SchemaClaim) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SchemaClaimRequiredTitleRule:
    message: str

    def check(self, item: SchemaClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaClaimValidator:
    """Runs every rule of a schema claim."""

    rules: list[SchemaClaimRule]

    def validate(self, item: SchemaClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_claim_validator() -> SchemaClaimValidator:
    return SchemaClaimValidator(
        rules=[SchemaClaimCodePrefixRule(prefix="X"), SchemaClaimCapacityRangeRule(min=80, max=1000), SchemaClaimBatchSizeRangeRule(min=64, max=255), SchemaClaimRequiredTitleRule(message="schema claim needs a value")],
    )


class SchemaClaimStore(Protocol):
    """Keeps schema claims by code."""

    def find(self, code: str) -> SchemaClaim | None: ...

    def save(self, item: SchemaClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaClaim]: ...


@dataclass
class MemorySchemaClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaClaim]
    order: list[str]

    def find(self, code: str) -> SchemaClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaClaim) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[SchemaClaim]:
        out: list[SchemaClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_claim_store() -> SchemaClaimStore:
    return MemorySchemaClaimStore(items={}, order=[])


@dataclass
class CachedSchemaClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaClaimStore
    entries: dict[str, SchemaClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaClaim]:
        return self.inner.list()


def new_cached_schema_claim_store(inner: MemorySchemaClaimStore, ttl: int, clock: Clock) -> SchemaClaimStore:
    return CachedSchemaClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaClaimQuery:
    """Selects schema claims. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaClaim]) -> list[SchemaClaim]:
        matched: list[SchemaClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_claims(store: SchemaClaimStore, query: SchemaClaimQuery) -> list[SchemaClaim]:
    return query.apply(store.list())


class SchemaClaimFactor(Protocol):
    """One step of the schema claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaClaim, value: float) -> float: ...


@dataclass
class RoundingSchemaClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSchemaClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSchemaClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSchemaClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaClaimWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: SchemaClaim, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class CapSchemaClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SchemaClaimEngine:
    """Runs the schema claim steps in order and keeps a trace of each."""

    steps: list[SchemaClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaClaim) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_claim_engine(flags: Registry) -> SchemaClaimEngine:
    return SchemaClaimEngine(
        steps=[RoundingSchemaClaimAdjuster(step=1.0), MinimumSchemaClaimAdjuster(minimum=12.1), TieredSchemaClaimAdjuster(bounds=[3866.0, 5320.0, 9088.0], rates=[0.98, 1.17, 0.96]), FlaggedSchemaClaimAdjuster(flags=flags, flag="schema-claim-weighted", percent=-9.5), SchemaClaimWeightOffsetAdjuster(weight=1.51), CapSchemaClaimAdjuster(cap=22746.0)],
        trace=[],
        floor=0.1,
        ceiling=7276.8,
    )


@dataclass
class SchemaClaimReport:
    """Totals of schema claims by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_schema_claim_report(title: str, items: list[SchemaClaim], clock: Clock) -> SchemaClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SchemaClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaClaimWorkflow:
    """Moves schema claims through their life cycle and keeps a journal of what it did."""

    store: SchemaClaimStore
    validator: SchemaClaimValidator
    clock: Clock
    journal: list[str]
    engine: SchemaClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema claim {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_claim_workflow(store: SchemaClaimStore, clock: Clock, flags: Registry) -> SchemaClaimWorkflow:
    return SchemaClaimWorkflow(
        store=store,
        validator=default_schema_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_claim_engine(flags),
    )


def classify_schema_claim(score: float) -> str:
    """Names the band a schema claim score falls in."""
    if score < 12.4:
        return "high"
    if score < 25.8:
        return "low"
    if score < 56.2:
        return "elevated"
    if score < 92.9:
        return "critical"
    return "watch"


def probe_schema_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_consumer_lag_variances_for_claim(items: list[LegacyConsumerLagVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_schema_claims_from_variance(items: list[LegacyConsumerLagVariance]) -> list[SchemaClaim]:
    out: list[SchemaClaim] = []
    for item in items:
        derived = new_schema_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_schema_claim(item: SchemaClaim) -> str:
    return classify_consumer_lag_digest(item.adjusted_exposure())
