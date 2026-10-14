"""Classification schedules: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.batch.batched_certification_rule import (
    BatchedCertificationRule,
    classify_batched_certification_rule,
)
from acme_data.domains.catalogops.domain.snapshot.domain_schedule import domain_schedule_weight
from acme_data.domains.catalogops.domain.snapshot.domain_segment import DomainSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationScheduleStatus(StrEnum):
    """Where a classification schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationSchedule:
    """The record of a classification schedule and its current status."""

    code: str
    label: str
    weight: float
    bytes_scanned: int
    accuracy: float
    version: int
    status: ClassificationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationScheduleStatus) -> bool:
        match self.status:
            case ClassificationScheduleStatus.REQUESTED:
                return next_ == ClassificationScheduleStatus.REVOKED
            case ClassificationScheduleStatus.GRANTED:
                return next_ == ClassificationScheduleStatus.REVOKED or next_ == ClassificationScheduleStatus.EXPIRED
            case ClassificationScheduleStatus.REVOKED:
                match next_:
                    case ClassificationScheduleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(self.accuracy - float(self.bytes_scanned), 2)

    def copy(self) -> ClassificationSchedule:
        return ClassificationSchedule(
            code=self.code,
            label=self.label,
            weight=self.weight,
            bytes_scanned=self.bytes_scanned,
            accuracy=self.accuracy,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_classification_schedule(code: str, label: str) -> ClassificationSchedule:
    """Starts a classification schedule in status requested."""
    return ClassificationSchedule(
        code=code,
        label=label,
        weight=0.0,
        bytes_scanned=0,
        accuracy=0.0,
        version=0,
        status=ClassificationScheduleStatus.REQUESTED,
    )


class ClassificationScheduleRule(Protocol):
    """A rule a classification schedule must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationSchedule) -> list[str]: ...


@dataclass
class ClassificationScheduleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ClassificationSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ClassificationScheduleWeightRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationSchedule) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationScheduleLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationScheduleValidator:
    """Runs every rule of a classification schedule."""

    rules: list[ClassificationScheduleRule]

    def validate(self, item: ClassificationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_schedule_validator() -> ClassificationScheduleValidator:
    return ClassificationScheduleValidator(
        rules=[ClassificationScheduleAllowedLabelRule(allowed=["capped", "adaptive", "batched"]), ClassificationScheduleWeightRangeRule(min=0.1, max=4072.5), ClassificationScheduleLabelLengthRule(max_length=1000)],
    )


class ClassificationScheduleStore(Protocol):
    """Keeps classification schedules by code."""

    def find(self, code: str) -> ClassificationSchedule | None: ...

    def save(self, item: ClassificationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationSchedule]: ...


@dataclass
class MemoryClassificationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationSchedule]
    order: list[str]

    def find(self, code: str) -> ClassificationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationSchedule) -> None:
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

    def list(self) -> list[ClassificationSchedule]:
        out: list[ClassificationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_schedule_store() -> ClassificationScheduleStore:
    return MemoryClassificationScheduleStore(items={}, order=[])


@dataclass
class CachedClassificationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationScheduleStore
    entries: dict[str, ClassificationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationSchedule]:
        return self.inner.list()


def new_cached_classification_schedule_store(
    inner: MemoryClassificationScheduleStore,
    ttl: int,
    clock: Clock,
) -> ClassificationScheduleStore:
    return CachedClassificationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationScheduleQuery:
    """Selects classification schedules. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationSchedule]) -> list[ClassificationSchedule]:
        matched: list[ClassificationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_schedules(
    store: ClassificationScheduleStore,
    query: ClassificationScheduleQuery,
) -> list[ClassificationSchedule]:
    return query.apply(store.list())


class ClassificationScheduleModifier(Protocol):
    """One step of the classification schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationSchedule, value: float) -> float: ...


@dataclass
class FlaggedClassificationScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumClassificationScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingClassificationScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredClassificationScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ClassificationScheduleVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ClassificationSchedule, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class PercentClassificationScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationScheduleEngine:
    """Runs the classification schedule steps in order and keeps a trace of each."""

    steps: list[ClassificationScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationSchedule) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_schedule_engine(flags: Registry) -> ClassificationScheduleEngine:
    return ClassificationScheduleEngine(
        steps=[FlaggedClassificationScheduleAdjuster(flags=flags, flag="classification-schedule-adaptive", percent=7.1), MinimumClassificationScheduleAdjuster(minimum=14.9), RoundingClassificationScheduleAdjuster(step=0.25), TieredClassificationScheduleAdjuster(bounds=[1446.0, 5679.0, 8541.0], rates=[1.03, 1.04, 1.16]), ClassificationScheduleVersionOffsetAdjuster(weight=0.34), PercentClassificationScheduleAdjuster(percent=-13.4)],
        trace=[],
        floor=4.4,
        ceiling=93635.3,
    )


@dataclass
class ClassificationScheduleView:
    """How screens and exports show a classification schedule."""

    code_text: str
    label: str
    weight: str
    bytes_scanned_text: str
    accuracy_text: str
    version: str
    status_label: str


def to_classification_schedule_view(item: ClassificationSchedule) -> ClassificationScheduleView:
    return ClassificationScheduleView(
        code_text=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        accuracy_text=format(item.accuracy, ".2f"),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_classification_schedule_views(items: list[ClassificationSchedule]) -> list[ClassificationScheduleView]:
    views: list[ClassificationScheduleView] = []
    for item in items:
        views.append(to_classification_schedule_view(item))
    return views


def sum_classification_schedule_view(view: ClassificationScheduleView) -> float:
    parsed_weight = float(view.weight)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_weight + float(parsed_bytes_scanned) + parsed_accuracy


@dataclass
class ClassificationScheduleReport:
    """Totals of classification schedules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_classification_schedule_report(
    title: str,
    items: list[ClassificationSchedule],
    clock: Clock,
) -> ClassificationScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ClassificationScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classification_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61949.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61949.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classification_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_classification_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_domain_segments_for_schedule(items: list[DomainSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_classification_schedules_from_segment(items: list[DomainSegment]) -> list[ClassificationSchedule]:
    out: list[ClassificationSchedule] = []
    for item in items:
        derived = new_classification_schedule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_classification_schedule(item: ClassificationSchedule) -> float:
    return domain_schedule_weight(9, True)


def summarize_batched_certification_rules_for_schedule(items: list[BatchedCertificationRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_classification_schedules_from_rule(
    items: list[BatchedCertificationRule],
) -> list[ClassificationSchedule]:
    out: list[ClassificationSchedule] = []
    for item in items:
        derived = new_classification_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_classification_schedule(item: ClassificationSchedule) -> str:
    return classify_batched_certification_rule(item.effective_volume())
