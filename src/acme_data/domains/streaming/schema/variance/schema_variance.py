"""Schema variances: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SchemaVarianceStatus(StrEnum):
    """Where a schema variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SchemaVariance:
    """A schema variance as the schema team keeps it."""

    code: str
    name: str
    reviewer: str
    watermark: int
    sequence: int
    country: str
    freshness_hours: int
    summary: str
    retries: int
    status: SchemaVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SchemaVarianceStatus) -> bool:
        match self.status:
            case SchemaVarianceStatus.PROPOSED:
                return next_ == SchemaVarianceStatus.APPROVED
            case SchemaVarianceStatus.APPROVED:
                match next_:
                    case SchemaVarianceStatus.WITHDRAWN:
                        return True
                return False
            case SchemaVarianceStatus.REJECTED:
                return next_ == SchemaVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: SchemaVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.retries) - float(self.sequence), 2)

    def copy(self) -> SchemaVariance:
        return SchemaVariance(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            watermark=self.watermark,
            sequence=self.sequence,
            country=self.country,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schema_variance(code: str, name: str) -> SchemaVariance:
    """Starts a schema variance in status proposed."""
    return SchemaVariance(
        code=code,
        name=name,
        reviewer="",
        watermark=0,
        sequence=0,
        country="",
        freshness_hours=0,
        summary="",
        retries=0,
        status=SchemaVarianceStatus.PROPOSED,
    )


class SchemaVarianceRule(Protocol):
    """A rule a schema variance must pass. Check returns its problems, or none."""

    def check(self, item: SchemaVariance) -> list[str]: ...


@dataclass
class SchemaVarianceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SchemaVariance) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaVarianceRequiredNameRule:
    message: str

    def check(self, item: SchemaVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaVarianceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SchemaVariance) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class SchemaVarianceCodeLengthRule:
    max_length: int

    def check(self, item: SchemaVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaVarianceValidator:
    """Runs every rule of a schema variance."""

    rules: list[SchemaVarianceRule]

    def validate(self, item: SchemaVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_variance_validator() -> SchemaVarianceValidator:
    return SchemaVarianceValidator(
        rules=[SchemaVarianceWatermarkRangeRule(min=80, max=255), SchemaVarianceRequiredNameRule(message="schema variance needs this field"), SchemaVarianceFreshnessHoursRangeRule(min=120, max=255), SchemaVarianceCodeLengthRule(max_length=64)],
    )


class SchemaVarianceStore(Protocol):
    """Keeps schema variances by code."""

    def find(self, code: str) -> SchemaVariance | None: ...

    def save(self, item: SchemaVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaVariance]: ...


@dataclass
class MemorySchemaVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaVariance]
    order: list[str]

    def find(self, code: str) -> SchemaVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaVariance) -> None:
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

    def list(self) -> list[SchemaVariance]:
        out: list[SchemaVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_variance_store() -> SchemaVarianceStore:
    return MemorySchemaVarianceStore(items={}, order=[])


@dataclass
class CachedSchemaVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaVarianceStore
    entries: dict[str, SchemaVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaVariance]:
        return self.inner.list()


def new_cached_schema_variance_store(
    inner: MemorySchemaVarianceStore,
    ttl: int,
    clock: Clock,
) -> SchemaVarianceStore:
    return CachedSchemaVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaVarianceQuery:
    """Selects schema variances. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaVariance]) -> list[SchemaVariance]:
        matched: list[SchemaVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_variances(store: SchemaVarianceStore, query: SchemaVarianceQuery) -> list[SchemaVariance]:
    return query.apply(store.list())


class SchemaVarianceAdjuster(Protocol):
    """One step of the schema variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaVariance, value: float) -> float: ...


@dataclass
class FlaggedSchemaVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSchemaVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSchemaVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SchemaVarianceFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: SchemaVariance, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class SchemaVarianceEngine:
    """Runs the schema variance steps in order and keeps a trace of each."""

    steps: list[SchemaVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaVariance) -> float:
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

    def evaluate_all(self, items: list[SchemaVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_variance_engine(flags: Registry) -> SchemaVarianceEngine:
    return SchemaVarianceEngine(
        steps=[FlaggedSchemaVarianceAdjuster(flags=flags, flag="schema-variance-manual", percent=1.0), PercentSchemaVarianceAdjuster(percent=-24.9), MinimumSchemaVarianceAdjuster(minimum=32.3), CapSchemaVarianceAdjuster(cap=46204.0), SchemaVarianceFreshnessHoursOffsetAdjuster(weight=0.34)],
        trace=[],
        floor=1.3,
        ceiling=89001.2,
    )


@dataclass
class SchemaVarianceView:
    """How screens and exports show a schema variance."""

    code: str
    name: str
    reviewer_text: str
    watermark: str
    sequence: str
    country_text: str
    freshness_hours: str
    summary: str
    retries_text: str
    status_label: str


def to_schema_variance_view(item: SchemaVariance) -> SchemaVarianceView:
    return SchemaVarianceView(
        code=item.code,
        name=item.name,
        reviewer_text=item.reviewer,
        watermark=str(item.watermark),
        sequence=str(item.sequence),
        country_text=item.country,
        freshness_hours=str(item.freshness_hours),
        summary=item.summary,
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_schema_variance_views(items: list[SchemaVariance]) -> list[SchemaVarianceView]:
    views: list[SchemaVarianceView] = []
    for item in items:
        views.append(to_schema_variance_view(item))
    return views


def sum_schema_variance_view(view: SchemaVarianceView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_sequence = int(view.sequence)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_watermark) + float(parsed_sequence) + float(parsed_freshness_hours)


@dataclass
class SchemaVarianceDesk:
    """Moves schema variances through their life cycle and keeps a journal of what it did."""

    store: SchemaVarianceStore
    validator: SchemaVarianceValidator
    clock: Clock
    journal: list[str]
    engine: SchemaVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema variance {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_schema_variance_desk(store: SchemaVarianceStore, clock: Clock, flags: Registry) -> SchemaVarianceDesk:
    return SchemaVarianceDesk(
        store=store,
        validator=default_schema_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_variance_engine(flags),
    )


def probe_schema_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def schema_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48927.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48927.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_schema_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
