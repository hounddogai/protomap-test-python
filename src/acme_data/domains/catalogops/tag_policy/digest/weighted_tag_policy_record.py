"""Weighted tag policy records: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedTagPolicyRecordStatus(StrEnum):
    """Where a weighted tag policy record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedTagPolicyRecord:
    """A weighted tag policy record as the tag policy team keeps it."""

    code: str
    title: str
    accuracy: float
    grace_days: int
    unit: str
    checksum: str
    owner_id: str
    window_days: int
    status: WeightedTagPolicyRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTagPolicyRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedTagPolicyRecordStatus) -> bool:
        match self.status:
            case WeightedTagPolicyRecordStatus.PROPOSED:
                match next_:
                    case WeightedTagPolicyRecordStatus.REJECTED:
                        return True
                return False
            case WeightedTagPolicyRecordStatus.APPROVED:
                match next_:
                    case WeightedTagPolicyRecordStatus.REJECTED | WeightedTagPolicyRecordStatus.WITHDRAWN:
                        return True
                return False
            case WeightedTagPolicyRecordStatus.REJECTED:
                return next_ == WeightedTagPolicyRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedTagPolicyRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted tag policy record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) - float(self.grace_days), 2)

    def copy(self) -> WeightedTagPolicyRecord:
        return WeightedTagPolicyRecord(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            unit=self.unit,
            checksum=self.checksum,
            owner_id=self.owner_id,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_tag_policy_record(code: str, title: str) -> WeightedTagPolicyRecord:
    """Starts a weighted tag policy record in status proposed."""
    return WeightedTagPolicyRecord(
        code=code,
        title=title,
        accuracy=0.0,
        grace_days=0,
        unit="",
        checksum="",
        owner_id="",
        window_days=0,
        status=WeightedTagPolicyRecordStatus.PROPOSED,
    )


class WeightedTagPolicyRecordRule(Protocol):
    """A rule a weighted tag policy record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTagPolicyRecord) -> list[str]: ...


@dataclass
class WeightedTagPolicyRecordUnitLengthRule:
    max_length: int

    def check(self, item: WeightedTagPolicyRecord) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTagPolicyRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: WeightedTagPolicyRecord) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTagPolicyRecordRequiredUnitRule:
    message: str

    def check(self, item: WeightedTagPolicyRecord) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTagPolicyRecordChecksumLengthRule:
    max_length: int

    def check(self, item: WeightedTagPolicyRecord) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTagPolicyRecordRequiredTitleRule:
    message: str

    def check(self, item: WeightedTagPolicyRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTagPolicyRecordRequiredChecksumRule:
    message: str

    def check(self, item: WeightedTagPolicyRecord) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTagPolicyRecordValidator:
    """Runs every rule of a weighted tag policy record."""

    rules: list[WeightedTagPolicyRecordRule]

    def validate(self, item: WeightedTagPolicyRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedTagPolicyRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTagPolicyRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_tag_policy_record_validator() -> WeightedTagPolicyRecordValidator:
    return WeightedTagPolicyRecordValidator(
        rules=[WeightedTagPolicyRecordUnitLengthRule(max_length=80), WeightedTagPolicyRecordAccuracyRangeRule(min=5.1, max=1217.9), WeightedTagPolicyRecordRequiredUnitRule(message="weighted tag policy record needs a value"), WeightedTagPolicyRecordChecksumLengthRule(max_length=1000), WeightedTagPolicyRecordRequiredTitleRule(message="weighted tag policy record needs a value"), WeightedTagPolicyRecordRequiredChecksumRule(message="weighted tag policy record needs an entry")],
    )


class WeightedTagPolicyRecordStore(Protocol):
    """Keeps weighted tag policy records by code."""

    def find(self, code: str) -> WeightedTagPolicyRecord | None: ...

    def save(self, item: WeightedTagPolicyRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTagPolicyRecord]: ...


@dataclass
class MemoryWeightedTagPolicyRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTagPolicyRecord]
    order: list[str]

    def find(self, code: str) -> WeightedTagPolicyRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTagPolicyRecord) -> None:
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

    def list(self) -> list[WeightedTagPolicyRecord]:
        out: list[WeightedTagPolicyRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_tag_policy_record_store() -> WeightedTagPolicyRecordStore:
    return MemoryWeightedTagPolicyRecordStore(items={}, order=[])


@dataclass
class CachedWeightedTagPolicyRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTagPolicyRecordStore
    entries: dict[str, WeightedTagPolicyRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTagPolicyRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTagPolicyRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTagPolicyRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTagPolicyRecord]:
        return self.inner.list()


def new_cached_weighted_tag_policy_record_store(
    inner: MemoryWeightedTagPolicyRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedTagPolicyRecordStore:
    return CachedWeightedTagPolicyRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTagPolicyRecordQuery:
    """Selects weighted tag policy records. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTagPolicyRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTagPolicyRecord]) -> list[WeightedTagPolicyRecord]:
        matched: list[WeightedTagPolicyRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_tag_policy_records(
    store: WeightedTagPolicyRecordStore,
    query: WeightedTagPolicyRecordQuery,
) -> list[WeightedTagPolicyRecord]:
    return query.apply(store.list())


class WeightedTagPolicyRecordModifier(Protocol):
    """One step of the weighted tag policy record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float: ...


@dataclass
class WeightedTagPolicyRecordAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingWeightedTagPolicyRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitWeightedTagPolicyRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedWeightedTagPolicyRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedTagPolicyRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedTagPolicyRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedTagPolicyRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedTagPolicyRecordEngine:
    """Runs the weighted tag policy record steps in order and keeps a trace of each."""

    steps: list[WeightedTagPolicyRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedTagPolicyRecord) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[WeightedTagPolicyRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_tag_policy_record_engine(flags: Registry) -> WeightedTagPolicyRecordEngine:
    return WeightedTagPolicyRecordEngine(
        steps=[WeightedTagPolicyRecordAccuracyOffsetAdjuster(weight=1.21), RoundingWeightedTagPolicyRecordAdjuster(step=0.05), UnitWeightedTagPolicyRecordAdjuster(factors={"central": 1.21, "east": 1.36, "north": 1.14}), FlaggedWeightedTagPolicyRecordAdjuster(flags=flags, flag="weighted-tag-policy-record-capped", percent=0.7), TieredWeightedTagPolicyRecordAdjuster(bounds=[2049.0, 3370.0, 4444.0], rates=[0.89, 0.86, 1.17]), PercentWeightedTagPolicyRecordAdjuster(percent=-1.9)],
        trace=[],
        floor=3.1,
        ceiling=62884.0,
    )


@dataclass
class WeightedTagPolicyRecordView:
    """How screens and exports show a weighted tag policy record."""

    code: str
    title: str
    accuracy: str
    grace_days_text: str
    unit: str
    checksum: str
    owner_id: str
    window_days: str
    status_label: str


def to_weighted_tag_policy_record_view(item: WeightedTagPolicyRecord) -> WeightedTagPolicyRecordView:
    return WeightedTagPolicyRecordView(
        code=item.code,
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        grace_days_text=str(item.grace_days),
        unit=truncate(item.unit, 80),
        checksum=item.checksum,
        owner_id=truncate(item.owner_id, 64),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_tag_policy_record_views(items: list[WeightedTagPolicyRecord]) -> list[WeightedTagPolicyRecordView]:
    views: list[WeightedTagPolicyRecordView] = []
    for item in items:
        views.append(to_weighted_tag_policy_record_view(item))
    return views


def sum_weighted_tag_policy_record_view(view: WeightedTagPolicyRecordView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_grace_days = int(view.grace_days_text)
    parsed_window_days = int(view.window_days)
    return parsed_accuracy + float(parsed_grace_days) + float(parsed_window_days)


@dataclass
class WeightedTagPolicyRecordService:
    """Moves weighted tag policy records through their life cycle and keeps a journal of what it did."""

    store: WeightedTagPolicyRecordStore
    validator: WeightedTagPolicyRecordValidator
    clock: Clock
    journal: list[str]
    engine: WeightedTagPolicyRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted tag policy record {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedTagPolicyRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted tag policy record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedTagPolicyRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted tag policy record {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_tag_policy_record_service(
    store: WeightedTagPolicyRecordStore,
    clock: Clock,
    flags: Registry,
) -> WeightedTagPolicyRecordService:
    return WeightedTagPolicyRecordService(
        store=store,
        validator=default_weighted_tag_policy_record_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_tag_policy_record_engine(flags),
    )


def merge_weighted_tag_policy_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_tag_policy_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-tag-policy-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_weighted_tag_policy_record(score: float) -> str:
    """Names the band a weighted tag policy record score falls in."""
    if score < 12.8:
        return "ok"
    if score < 83.3:
        return "watch"
    return "low"


def weighted_tag_policy_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
