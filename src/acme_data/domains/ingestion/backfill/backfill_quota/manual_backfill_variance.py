"""Manual backfill variances: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualBackfillVarianceStatus(StrEnum):
    """Where a manual backfill variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualBackfillVariance:
    """The record of a manual backfill variance and its current status."""

    code: str
    name: str
    contact_email: str
    notes: str
    ceiling: float
    quantity: int
    timezone: str
    watermark: int
    status: ManualBackfillVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillVarianceStatus) -> bool:
        match self.status:
            case ManualBackfillVarianceStatus.CREATED:
                match next_:
                    case ManualBackfillVarianceStatus.VALIDATED | ManualBackfillVarianceStatus.RETIRED:
                        return True
                return False
            case ManualBackfillVarianceStatus.VALIDATED:
                return next_ == ManualBackfillVarianceStatus.PUBLISHED or next_ == ManualBackfillVarianceStatus.RETIRED
            case ManualBackfillVarianceStatus.PUBLISHED:
                match next_:
                    case ManualBackfillVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBackfillVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual backfill variance'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.ceiling * float(self.watermark), 2)

    def copy(self) -> ManualBackfillVariance:
        return ManualBackfillVariance(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            notes=self.notes,
            ceiling=self.ceiling,
            quantity=self.quantity,
            timezone=self.timezone,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_backfill_variance(code: str, name: str) -> ManualBackfillVariance:
    """Starts a manual backfill variance in status created."""
    return ManualBackfillVariance(
        code=code,
        name=name,
        contact_email="",
        notes="",
        ceiling=0.0,
        quantity=0,
        timezone="",
        watermark=0,
        status=ManualBackfillVarianceStatus.CREATED,
    )


class ManualBackfillVarianceRule(Protocol):
    """A rule a manual backfill variance must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillVariance) -> list[str]: ...


@dataclass
class ManualBackfillVarianceAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ManualBackfillVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is too long"]
        return []


@dataclass
class ManualBackfillVarianceCodePrefixRule:
    prefix: str

    def check(self, item: ManualBackfillVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualBackfillVarianceRequiredNameRule:
    message: str

    def check(self, item: ManualBackfillVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillVarianceRequiredNotesRule:
    message: str

    def check(self, item: ManualBackfillVariance) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillVarianceRequiredContactEmailRule:
    message: str

    def check(self, item: ManualBackfillVariance) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillVarianceValidator:
    """Runs every rule of a manual backfill variance."""

    rules: list[ManualBackfillVarianceRule]

    def validate(self, item: ManualBackfillVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualBackfillVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_variance_validator() -> ManualBackfillVarianceValidator:
    return ManualBackfillVarianceValidator(
        rules=[ManualBackfillVarianceAllowedNotesRule(allowed=["seasonal", "tiered"]), ManualBackfillVarianceCodePrefixRule(prefix="ACM"), ManualBackfillVarianceRequiredNameRule(message="manual backfill variance needs this field"), ManualBackfillVarianceRequiredNotesRule(message="manual backfill variance needs this field"), ManualBackfillVarianceRequiredContactEmailRule(message="manual backfill variance needs an entry")],
    )


class ManualBackfillVarianceStore(Protocol):
    """Keeps manual backfill variances by code."""

    def find(self, code: str) -> ManualBackfillVariance | None: ...

    def save(self, item: ManualBackfillVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillVariance]: ...


@dataclass
class MemoryManualBackfillVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillVariance]
    order: list[str]

    def find(self, code: str) -> ManualBackfillVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillVariance) -> None:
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

    def list(self) -> list[ManualBackfillVariance]:
        out: list[ManualBackfillVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_variance_store() -> ManualBackfillVarianceStore:
    return MemoryManualBackfillVarianceStore(items={}, order=[])


@dataclass
class CachedManualBackfillVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillVarianceStore
    entries: dict[str, ManualBackfillVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillVariance]:
        return self.inner.list()


def new_cached_manual_backfill_variance_store(
    inner: MemoryManualBackfillVarianceStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillVarianceStore:
    return CachedManualBackfillVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillVarianceQuery:
    """Selects manual backfill variances. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillVariance]) -> list[ManualBackfillVariance]:
        matched: list[ManualBackfillVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_variances(
    store: ManualBackfillVarianceStore,
    query: ManualBackfillVarianceQuery,
) -> list[ManualBackfillVariance]:
    return query.apply(store.list())


class ManualBackfillVarianceStep(Protocol):
    """One step of the manual backfill variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBackfillVariance, value: float) -> float: ...


@dataclass
class ManualBackfillVarianceWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ManualBackfillVariance, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RoundingManualBackfillVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualBackfillVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualBackfillVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualBackfillVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualBackfillVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBackfillVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualBackfillVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualBackfillVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameManualBackfillVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualBackfillVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualBackfillVarianceEngine:
    """Runs the manual backfill variance steps in order and keeps a trace of each."""

    steps: list[ManualBackfillVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualBackfillVariance) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualBackfillVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_backfill_variance_engine(flags: Registry) -> ManualBackfillVarianceEngine:
    return ManualBackfillVarianceEngine(
        steps=[ManualBackfillVarianceWatermarkOffsetAdjuster(weight=0.26), RoundingManualBackfillVarianceAdjuster(step=0.5), TieredManualBackfillVarianceAdjuster(bounds=[2785.0, 4207.0, 4473.0, 5739.0], rates=[1.09, 0.94, 1.01, 1.12]), FlaggedManualBackfillVarianceAdjuster(flags=flags, flag="manual-backfill-variance-adaptive", percent=-2.8), PercentManualBackfillVarianceAdjuster(percent=7.5), NameManualBackfillVarianceAdjuster(factors={"east": 0.95})],
        trace=[],
        floor=0.5,
        ceiling=41702.6,
    )


@dataclass
class ManualBackfillVarianceReport:
    """Totals of manual backfill variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_manual_backfill_variance_report(
    title: str,
    items: list[ManualBackfillVariance],
    clock: Clock,
) -> ManualBackfillVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualBackfillVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualBackfillVarianceCoordinator:
    """Moves manual backfill variances through their life cycle and keeps a journal of what it did."""

    store: ManualBackfillVarianceStore
    validator: ManualBackfillVarianceValidator
    clock: Clock
    journal: list[str]
    engine: ManualBackfillVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBackfillVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBackfillVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill variance {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_backfill_variance_coordinator(
    store: ManualBackfillVarianceStore,
    clock: Clock,
    flags: Registry,
) -> ManualBackfillVarianceCoordinator:
    return ManualBackfillVarianceCoordinator(
        store=store,
        validator=default_manual_backfill_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_backfill_variance_engine(flags),
    )


def normalize_manual_backfill_variance_code(code: str) -> str:
    """Puts a manual backfill variance code in its canonical MBV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MBV-"):
        return clean
    return f"MBV-{clean.replace(' ', '-')}"


def merge_manual_backfill_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_backfill_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_backfill_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
