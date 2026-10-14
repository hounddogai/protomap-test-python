"""Capped certification records: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCertificationRecordStatus(StrEnum):
    """Where a capped certification record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedCertificationRecord:
    """The record of a capped certification record and its current status."""

    code: str
    label: str
    unit: str
    visible: bool
    accuracy: float
    revision: int
    status: CappedCertificationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCertificationRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCertificationRecordStatus) -> bool:
        match self.status:
            case CappedCertificationRecordStatus.CREATED:
                return next_ == CappedCertificationRecordStatus.RETIRED
            case CappedCertificationRecordStatus.VALIDATED:
                return next_ == CappedCertificationRecordStatus.PUBLISHED or next_ == CappedCertificationRecordStatus.RETIRED
            case CappedCertificationRecordStatus.PUBLISHED:
                match next_:
                    case CappedCertificationRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCertificationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped certification record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) + self.accuracy, 2)

    def copy(self) -> CappedCertificationRecord:
        return CappedCertificationRecord(
            code=self.code,
            label=self.label,
            unit=self.unit,
            visible=self.visible,
            accuracy=self.accuracy,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_certification_record(code: str, label: str) -> CappedCertificationRecord:
    """Starts a capped certification record in status created."""
    return CappedCertificationRecord(
        code=code,
        label=label,
        unit="",
        visible=False,
        accuracy=0.0,
        revision=0,
        status=CappedCertificationRecordStatus.CREATED,
    )


class CappedCertificationRecordRule(Protocol):
    """A rule a capped certification record must pass. Check returns its problems, or none."""

    def check(self, item: CappedCertificationRecord) -> list[str]: ...


@dataclass
class CappedCertificationRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CappedCertificationRecord) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCertificationRecordVisibleGuardRule:
    limit: float

    def check(self, item: CappedCertificationRecord) -> list[str]:
        if item.visible and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while visible"]
        return []


@dataclass
class CappedCertificationRecordRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedCertificationRecord) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CappedCertificationRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedCertificationRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class CappedCertificationRecordCodeLengthRule:
    max_length: int

    def check(self, item: CappedCertificationRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCertificationRecordRequiredLabelRule:
    message: str

    def check(self, item: CappedCertificationRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCertificationRecordValidator:
    """Runs every rule of a capped certification record."""

    rules: list[CappedCertificationRecordRule]

    def validate(self, item: CappedCertificationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCertificationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCertificationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_certification_record_validator() -> CappedCertificationRecordValidator:
    return CappedCertificationRecordValidator(
        rules=[CappedCertificationRecordAccuracyRangeRule(min=2.2, max=1922.6), CappedCertificationRecordVisibleGuardRule(limit=4.3), CappedCertificationRecordRevisionRangeRule(min=16, max=1000), CappedCertificationRecordAllowedCodeRule(allowed=[]), CappedCertificationRecordCodeLengthRule(max_length=120), CappedCertificationRecordRequiredLabelRule(message="capped certification record needs an entry")],
    )


class CappedCertificationRecordStore(Protocol):
    """Keeps capped certification records by code."""

    def find(self, code: str) -> CappedCertificationRecord | None: ...

    def save(self, item: CappedCertificationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCertificationRecord]: ...


@dataclass
class MemoryCappedCertificationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCertificationRecord]
    order: list[str]

    def find(self, code: str) -> CappedCertificationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCertificationRecord) -> None:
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

    def list(self) -> list[CappedCertificationRecord]:
        out: list[CappedCertificationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_certification_record_store() -> CappedCertificationRecordStore:
    return MemoryCappedCertificationRecordStore(items={}, order=[])


@dataclass
class CachedCappedCertificationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCertificationRecordStore
    entries: dict[str, CappedCertificationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCertificationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCertificationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCertificationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCertificationRecord]:
        return self.inner.list()


def new_cached_capped_certification_record_store(
    inner: MemoryCappedCertificationRecordStore,
    ttl: int,
    clock: Clock,
) -> CappedCertificationRecordStore:
    return CachedCappedCertificationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCertificationRecordQuery:
    """Selects capped certification records. Empty fields match all."""

    unit: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCertificationRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCertificationRecord]) -> list[CappedCertificationRecord]:
        matched: list[CappedCertificationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_certification_records(
    store: CappedCertificationRecordStore,
    query: CappedCertificationRecordQuery,
) -> list[CappedCertificationRecord]:
    return query.apply(store.list())


class CappedCertificationRecordFactor(Protocol):
    """One step of the capped certification record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCertificationRecord, value: float) -> float: ...


@dataclass
class UnitCappedCertificationRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedCertificationRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedCertificationRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCertificationRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedCertificationRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCertificationRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedCertificationRecordAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: CappedCertificationRecord, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapCappedCertificationRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCertificationRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedCertificationRecordEngine:
    """Runs the capped certification record steps in order and keeps a trace of each."""

    steps: list[CappedCertificationRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedCertificationRecord) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCertificationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_certification_record_engine(flags: Registry) -> CappedCertificationRecordEngine:
    return CappedCertificationRecordEngine(
        steps=[UnitCappedCertificationRecordAdjuster(factors={"east": 0.97}), FlaggedCappedCertificationRecordAdjuster(flags=flags, flag="capped-certification-record-default", percent=-9.7), RoundingCappedCertificationRecordAdjuster(step=5.0), CappedCertificationRecordAccuracyOffsetAdjuster(weight=0.17), CapCappedCertificationRecordAdjuster(cap=4153.0)],
        trace=[],
        floor=4.4,
        ceiling=37899.7,
    )


@dataclass
class CappedCertificationRecordReport:
    """Totals of capped certification records by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_certification_record_report(
    title: str,
    items: list[CappedCertificationRecord],
    clock: Clock,
) -> CappedCertificationRecordReport:
    groups: dict[str, list[CappedCertificationRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCertificationRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CappedCertificationRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_certification_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35749.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35749.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_certification_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
