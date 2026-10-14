"""Tiered schema policies: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.rule.dead_letter_assignment import DeadLetterAssignment
from acme_data.domains.streaming.dead_letter.rule.dead_letter_rule import normalize_dead_letter_rule_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredSchemaPolicyStatus(StrEnum):
    """Where a tiered schema policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredSchemaPolicy:
    """One tiered schema policy, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    description: str
    external_ref: str
    phone: str
    batch_size: int
    category: str
    threshold: float
    summary: str
    source: str
    status: TieredSchemaPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaPolicyStatus) -> bool:
        match self.status:
            case TieredSchemaPolicyStatus.NEW:
                return next_ == TieredSchemaPolicyStatus.RUNNING or next_ == TieredSchemaPolicyStatus.FAILED
            case TieredSchemaPolicyStatus.QUEUED:
                match next_:
                    case TieredSchemaPolicyStatus.FAILED:
                        return True
                return False
            case TieredSchemaPolicyStatus.RUNNING:
                return next_ == TieredSchemaPolicyStatus.DONE
            case TieredSchemaPolicyStatus.DONE:
                match next_:
                    case TieredSchemaPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSchemaPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.batch_size) - self.cost, 2)

    def copy(self) -> TieredSchemaPolicy:
        return TieredSchemaPolicy(
            code=self.code,
            title=self.title,
            cost=self.cost,
            description=self.description,
            external_ref=self.external_ref,
            phone=self.phone,
            batch_size=self.batch_size,
            category=self.category,
            threshold=self.threshold,
            summary=self.summary,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_schema_policy(code: str, title: str) -> TieredSchemaPolicy:
    """Starts a tiered schema policy in status new."""
    return TieredSchemaPolicy(
        code=code,
        title=title,
        cost=0.0,
        description="",
        external_ref="",
        phone="",
        batch_size=0,
        category="",
        threshold=0.0,
        summary="",
        source="",
        status=TieredSchemaPolicyStatus.NEW,
    )


class TieredSchemaPolicyRule(Protocol):
    """A rule a tiered schema policy must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaPolicy) -> list[str]: ...


@dataclass
class TieredSchemaPolicyExternalRefLengthRule:
    max_length: int

    def check(self, item: TieredSchemaPolicy) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaPolicyRequiredDescriptionRule:
    message: str

    def check(self, item: TieredSchemaPolicy) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaPolicyCodeLengthRule:
    max_length: int

    def check(self, item: TieredSchemaPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaPolicyRequiredExternalRefRule:
    message: str

    def check(self, item: TieredSchemaPolicy) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaPolicyCodePrefixRule:
    prefix: str

    def check(self, item: TieredSchemaPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSchemaPolicyValidator:
    """Runs every rule of a tiered schema policy."""

    rules: list[TieredSchemaPolicyRule]

    def validate(self, item: TieredSchemaPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredSchemaPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_policy_validator() -> TieredSchemaPolicyValidator:
    return TieredSchemaPolicyValidator(
        rules=[TieredSchemaPolicyExternalRefLengthRule(max_length=255), TieredSchemaPolicyRequiredDescriptionRule(message="tiered schema policy needs a value"), TieredSchemaPolicyCodeLengthRule(max_length=255), TieredSchemaPolicyRequiredExternalRefRule(message="tiered schema policy needs a value"), TieredSchemaPolicyCodePrefixRule(prefix="REF")],
    )


class TieredSchemaPolicyStore(Protocol):
    """Keeps tiered schema policies by code."""

    def find(self, code: str) -> TieredSchemaPolicy | None: ...

    def save(self, item: TieredSchemaPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaPolicy]: ...


@dataclass
class MemoryTieredSchemaPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaPolicy]
    order: list[str]

    def find(self, code: str) -> TieredSchemaPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaPolicy) -> None:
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

    def list(self) -> list[TieredSchemaPolicy]:
        out: list[TieredSchemaPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_policy_store() -> TieredSchemaPolicyStore:
    return MemoryTieredSchemaPolicyStore(items={}, order=[])


@dataclass
class CachedTieredSchemaPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaPolicyStore
    entries: dict[str, TieredSchemaPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaPolicy]:
        return self.inner.list()


def new_cached_tiered_schema_policy_store(
    inner: MemoryTieredSchemaPolicyStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaPolicyStore:
    return CachedTieredSchemaPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSchemaPolicyQuery:
    """Selects tiered schema policies. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaPolicy]) -> list[TieredSchemaPolicy]:
        matched: list[TieredSchemaPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_policies(
    store: TieredSchemaPolicyStore,
    query: TieredSchemaPolicyQuery,
) -> list[TieredSchemaPolicy]:
    return query.apply(store.list())


class TieredSchemaPolicyModifier(Protocol):
    """One step of the tiered schema policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSchemaPolicy, value: float) -> float: ...


@dataclass
class PercentTieredSchemaPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredSchemaPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredSchemaPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredSchemaPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredSchemaPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredSchemaPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredSchemaPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredSchemaPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSchemaPolicyEngine:
    """Runs the tiered schema policy steps in order and keeps a trace of each."""

    steps: list[TieredSchemaPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredSchemaPolicy) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredSchemaPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_schema_policy_engine() -> TieredSchemaPolicyEngine:
    return TieredSchemaPolicyEngine(
        steps=[PercentTieredSchemaPolicyAdjuster(percent=-12.7), CapTieredSchemaPolicyAdjuster(cap=24956.0), RoundingTieredSchemaPolicyAdjuster(step=5.0), MinimumTieredSchemaPolicyAdjuster(minimum=32.3)],
        trace=[],
        floor=0.6,
        ceiling=78907.5,
    )


@dataclass
class TieredSchemaPolicyReport:
    """Totals of tiered schema policies by category."""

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


def build_tiered_schema_policy_report(
    title: str,
    items: list[TieredSchemaPolicy],
    clock: Clock,
) -> TieredSchemaPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredSchemaPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_schema_policy(score: float) -> str:
    """Names the band a tiered schema policy score falls in."""
    if score < 18.9:
        return "watch"
    if score < 49.4:
        return "low"
    if score < 76.7:
        return "elevated"
    return "minimal"


def tiered_schema_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def tiered_schema_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_schema_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-schema-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dead_letter_assignments_for_policy(items: list[DeadLetterAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_tiered_schema_policies_from_assignment(items: list[DeadLetterAssignment]) -> list[TieredSchemaPolicy]:
    out: list[TieredSchemaPolicy] = []
    for item in items:
        derived = new_tiered_schema_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_tiered_schema_policy(item: TieredSchemaPolicy) -> str:
    return normalize_dead_letter_rule_code(item.code)
