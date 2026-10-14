"""Lenient guardrail mappings: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientGuardrailMappingStatus(StrEnum):
    """Where a lenient guardrail mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientGuardrailMapping:
    """One lenient guardrail mapping, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    attempts: int
    currency: str
    partition: str
    region: str
    window_days: int
    rate: float
    segment: str
    status: LenientGuardrailMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGuardrailMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientGuardrailMappingStatus) -> bool:
        match self.status:
            case LenientGuardrailMappingStatus.CREATED:
                match next_:
                    case LenientGuardrailMappingStatus.RETIRED:
                        return True
                return False
            case LenientGuardrailMappingStatus.VALIDATED:
                return next_ == LenientGuardrailMappingStatus.PUBLISHED or next_ == LenientGuardrailMappingStatus.RETIRED
            case LenientGuardrailMappingStatus.PUBLISHED:
                match next_:
                    case LenientGuardrailMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGuardrailMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient guardrail mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) + float(self.window_days), 2)

    def copy(self) -> LenientGuardrailMapping:
        return LenientGuardrailMapping(
            code=self.code,
            label=self.label,
            retries=self.retries,
            attempts=self.attempts,
            currency=self.currency,
            partition=self.partition,
            region=self.region,
            window_days=self.window_days,
            rate=self.rate,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_guardrail_mapping(code: str, label: str) -> LenientGuardrailMapping:
    """Starts a lenient guardrail mapping in status created."""
    return LenientGuardrailMapping(
        code=code,
        label=label,
        retries=0,
        attempts=0,
        currency="",
        partition="",
        region="",
        window_days=0,
        rate=0.0,
        segment="",
        status=LenientGuardrailMappingStatus.CREATED,
    )


class LenientGuardrailMappingRule(Protocol):
    """A rule a lenient guardrail mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientGuardrailMapping) -> list[str]: ...


@dataclass
class LenientGuardrailMappingRequiredLabelRule:
    message: str

    def check(self, item: LenientGuardrailMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailMappingCodePrefixRule:
    prefix: str

    def check(self, item: LenientGuardrailMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientGuardrailMappingAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientGuardrailMapping) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LenientGuardrailMappingRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LenientGuardrailMapping) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class LenientGuardrailMappingCodeLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailMappingLabelLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailMappingValidator:
    """Runs every rule of a lenient guardrail mapping."""

    rules: list[LenientGuardrailMappingRule]

    def validate(self, item: LenientGuardrailMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientGuardrailMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGuardrailMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_guardrail_mapping_validator() -> LenientGuardrailMappingValidator:
    return LenientGuardrailMappingValidator(
        rules=[LenientGuardrailMappingRequiredLabelRule(message="lenient guardrail mapping needs this field"), LenientGuardrailMappingCodePrefixRule(prefix="REF"), LenientGuardrailMappingAttemptsRangeRule(min=1000, max=86400), LenientGuardrailMappingRetriesRangeRule(min=64, max=80), LenientGuardrailMappingCodeLengthRule(max_length=80), LenientGuardrailMappingLabelLengthRule(max_length=32)],
    )


class LenientGuardrailMappingStore(Protocol):
    """Keeps lenient guardrail mappings by code."""

    def find(self, code: str) -> LenientGuardrailMapping | None: ...

    def save(self, item: LenientGuardrailMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGuardrailMapping]: ...


@dataclass
class MemoryLenientGuardrailMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGuardrailMapping]
    order: list[str]

    def find(self, code: str) -> LenientGuardrailMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGuardrailMapping) -> None:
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

    def list(self) -> list[LenientGuardrailMapping]:
        out: list[LenientGuardrailMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_guardrail_mapping_store() -> LenientGuardrailMappingStore:
    return MemoryLenientGuardrailMappingStore(items={}, order=[])


@dataclass
class CachedLenientGuardrailMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGuardrailMappingStore
    entries: dict[str, LenientGuardrailMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGuardrailMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGuardrailMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGuardrailMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGuardrailMapping]:
        return self.inner.list()


def new_cached_lenient_guardrail_mapping_store(
    inner: MemoryLenientGuardrailMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientGuardrailMappingStore:
    return CachedLenientGuardrailMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGuardrailMappingQuery:
    """Selects lenient guardrail mappings. Empty fields match all."""

    region: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGuardrailMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGuardrailMapping]) -> list[LenientGuardrailMapping]:
        matched: list[LenientGuardrailMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_guardrail_mappings(
    store: LenientGuardrailMappingStore,
    query: LenientGuardrailMappingQuery,
) -> list[LenientGuardrailMapping]:
    return query.apply(store.list())


class LenientGuardrailMappingFactor(Protocol):
    """One step of the lenient guardrail mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGuardrailMapping, value: float) -> float: ...


@dataclass
class RegionLenientGuardrailMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LenientGuardrailMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientGuardrailMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientGuardrailMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientGuardrailMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGuardrailMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientGuardrailMappingEngine:
    """Runs the lenient guardrail mapping steps in order and keeps a trace of each."""

    steps: list[LenientGuardrailMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientGuardrailMapping) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LenientGuardrailMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_guardrail_mapping_engine() -> LenientGuardrailMappingEngine:
    return LenientGuardrailMappingEngine(
        steps=[RegionLenientGuardrailMappingAdjuster(factors={"retail": 1.15, "west": 0.79, "online": 1.24}), CapLenientGuardrailMappingAdjuster(cap=29111.0), MinimumLenientGuardrailMappingAdjuster(minimum=5.7)],
        trace=[],
        floor=4.9,
        ceiling=1109.3,
    )


@dataclass
class LenientGuardrailMappingReport:
    """Totals of lenient guardrail mappings by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_lenient_guardrail_mapping_report(
    title: str,
    items: list[LenientGuardrailMapping],
    clock: Clock,
) -> LenientGuardrailMappingReport:
    groups: dict[str, list[LenientGuardrailMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGuardrailMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return LenientGuardrailMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientGuardrailMappingService:
    """Moves lenient guardrail mappings through their life cycle and keeps a journal of what it did."""

    store: LenientGuardrailMappingStore
    validator: LenientGuardrailMappingValidator
    clock: Clock
    journal: list[str]
    engine: LenientGuardrailMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGuardrailMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGuardrailMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail mapping {code} not found")
        result = self.engine.compute(item)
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


def new_lenient_guardrail_mapping_service(
    store: LenientGuardrailMappingStore,
    clock: Clock,
) -> LenientGuardrailMappingService:
    return LenientGuardrailMappingService(
        store=store,
        validator=default_lenient_guardrail_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_guardrail_mapping_engine(),
    )


def probe_lenient_guardrail_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-guardrail-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_lenient_guardrail_mapping(score: float) -> str:
    """Names the band a lenient guardrail mapping score falls in."""
    if score < 26.7:
        return "watch"
    if score < 47.0:
        return "ok"
    if score < 73.9:
        return "low"
    if score < 98.9:
        return "elevated"
    return "minimal"


def lenient_guardrail_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_guardrail_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
