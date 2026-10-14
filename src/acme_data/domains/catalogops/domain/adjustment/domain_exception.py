"""Domain exceptions: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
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
from acme_data.kit.text import normalize, truncate


class DomainExceptionStatus(StrEnum):
    """Where a domain exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DomainException:
    """The record of a domain exception and its current status."""

    code: str
    label: str
    watermark: int
    rate: float
    column: str
    status: DomainExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DomainExceptionStatus) -> bool:
        match self.status:
            case DomainExceptionStatus.NEW:
                match next_:
                    case DomainExceptionStatus.DONE:
                        return True
                return False
            case DomainExceptionStatus.QUEUED:
                match next_:
                    case DomainExceptionStatus.RUNNING:
                        return True
                return False
            case DomainExceptionStatus.RUNNING:
                return next_ == DomainExceptionStatus.DONE
            case DomainExceptionStatus.DONE:
                return next_ == DomainExceptionStatus.FAILED
        return False

    def move_to(self, next_: DomainExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) - self.rate, 2)

    def copy(self) -> DomainException:
        return DomainException(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            rate=self.rate,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_exception(code: str, label: str) -> DomainException:
    """Starts a domain exception in status new."""
    return DomainException(
        code=code,
        label=label,
        watermark=0,
        rate=0.0,
        column="",
        status=DomainExceptionStatus.NEW,
    )


class DomainExceptionRule(Protocol):
    """A rule a domain exception must pass. Check returns its problems, or none."""

    def check(self, item: DomainException) -> list[str]: ...


@dataclass
class DomainExceptionRequiredCodeRule:
    message: str

    def check(self, item: DomainException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainExceptionWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DomainException) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainExceptionCodeLengthRule:
    max_length: int

    def check(self, item: DomainException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainExceptionRequiredLabelRule:
    message: str

    def check(self, item: DomainException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainExceptionValidator:
    """Runs every rule of a domain exception."""

    rules: list[DomainExceptionRule]

    def validate(self, item: DomainException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_exception_validator() -> DomainExceptionValidator:
    return DomainExceptionValidator(
        rules=[DomainExceptionRequiredCodeRule(message="domain exception needs an entry"), DomainExceptionWatermarkRangeRule(min=16, max=86400), DomainExceptionCodeLengthRule(max_length=64), DomainExceptionRequiredLabelRule(message="domain exception needs a value")],
    )


class DomainExceptionStore(Protocol):
    """Keeps domain exceptions by code."""

    def find(self, code: str) -> DomainException | None: ...

    def save(self, item: DomainException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainException]: ...


@dataclass
class MemoryDomainExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainException]
    order: list[str]

    def find(self, code: str) -> DomainException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainException) -> None:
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

    def list(self) -> list[DomainException]:
        out: list[DomainException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_exception_store() -> DomainExceptionStore:
    return MemoryDomainExceptionStore(items={}, order=[])


@dataclass
class CachedDomainExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainExceptionStore
    entries: dict[str, DomainException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainException]:
        return self.inner.list()


def new_cached_domain_exception_store(
    inner: MemoryDomainExceptionStore,
    ttl: int,
    clock: Clock,
) -> DomainExceptionStore:
    return CachedDomainExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainExceptionQuery:
    """Selects domain exceptions. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainException]) -> list[DomainException]:
        matched: list[DomainException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_exceptions(store: DomainExceptionStore, query: DomainExceptionQuery) -> list[DomainException]:
    return query.apply(store.list())


class DomainExceptionModifier(Protocol):
    """One step of the domain exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainException, value: float) -> float: ...


@dataclass
class LabelDomainExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DomainException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDomainExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDomainExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainExceptionWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: DomainException, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class FlaggedDomainExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainExceptionEngine:
    """Runs the domain exception steps in order and keeps a trace of each."""

    steps: list[DomainExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DomainException) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_domain_exception_engine(flags: Registry) -> DomainExceptionEngine:
    return DomainExceptionEngine(
        steps=[LabelDomainExceptionAdjuster(factors={"south": 0.73}), PercentDomainExceptionAdjuster(percent=-3.6), TieredDomainExceptionAdjuster(bounds=[3914.0, 9956.0], rates=[0.99, 1.08]), DomainExceptionWatermarkOffsetAdjuster(weight=1.24), FlaggedDomainExceptionAdjuster(flags=flags, flag="domain-exception-strict", percent=6.9), MinimumDomainExceptionAdjuster(minimum=29.4)],
        trace=[],
        floor=0.4,
        ceiling=89988.0,
    )


@dataclass
class DomainExceptionView:
    """How screens and exports show a domain exception."""

    code_text: str
    label: str
    watermark: str
    rate_text: str
    column_text: str
    status_label: str


def to_domain_exception_view(item: DomainException) -> DomainExceptionView:
    return DomainExceptionView(
        code_text=truncate(item.code, 80),
        label=truncate(item.label, 80),
        watermark=str(item.watermark),
        rate_text=format(item.rate, ".2f"),
        column_text=truncate(item.column, 64),
        status_label=f"{item.status}".upper(),
    )


def to_domain_exception_views(items: list[DomainException]) -> list[DomainExceptionView]:
    views: list[DomainExceptionView] = []
    for item in items:
        views.append(to_domain_exception_view(item))
    return views


def sum_domain_exception_view(view: DomainExceptionView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate_text)
    return float(parsed_watermark) + parsed_rate


@dataclass
class DomainExceptionReport:
    """Totals of domain exceptions by label."""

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


def build_domain_exception_report(title: str, items: list[DomainException], clock: Clock) -> DomainExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DomainExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainExceptionWorkflow:
    """Moves domain exceptions through their life cycle and keeps a journal of what it did."""

    store: DomainExceptionStore
    validator: DomainExceptionValidator
    clock: Clock
    journal: list[str]
    engine: DomainExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain exception {code} not found")
        result = self.engine.run(item)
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


def new_domain_exception_workflow(
    store: DomainExceptionStore,
    clock: Clock,
    flags: Registry,
) -> DomainExceptionWorkflow:
    return DomainExceptionWorkflow(
        store=store,
        validator=default_domain_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_exception_engine(flags),
    )


def merge_domain_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_domain_exception_code(code: str) -> str:
    """Puts a domain exception code in its canonical DE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DE-"):
        return clean
    return f"DE-{clean.replace(' ', '-')}"


def classify_domain_exception(score: float) -> str:
    """Names the band a domain exception score falls in."""
    if score < 3.1:
        return "critical"
    if score < 4.1:
        return "ok"
    if score < 27.6:
        return "high"
    return "elevated"


def domain_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
