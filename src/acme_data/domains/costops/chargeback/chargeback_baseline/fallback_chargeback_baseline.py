"""Fallback chargeback baselines: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackChargebackBaselineStatus(StrEnum):
    """Where a fallback chargeback baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackChargebackBaseline:
    """A fallback chargeback baseline as the chargeback team keeps it."""

    code: str
    name: str
    label: str
    watermark: int
    currency: str
    starts_at: int
    status: FallbackChargebackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackChargebackBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackChargebackBaselineStatus) -> bool:
        match self.status:
            case FallbackChargebackBaselineStatus.IDLE:
                return next_ == FallbackChargebackBaselineStatus.READY or next_ == FallbackChargebackBaselineStatus.STOPPED
            case FallbackChargebackBaselineStatus.WARMING:
                return next_ == FallbackChargebackBaselineStatus.STOPPED
            case FallbackChargebackBaselineStatus.READY:
                match next_:
                    case FallbackChargebackBaselineStatus.DRAINING | FallbackChargebackBaselineStatus.STOPPED:
                        return True
                return False
            case FallbackChargebackBaselineStatus.DRAINING:
                return next_ == FallbackChargebackBaselineStatus.STOPPED
        return False

    def move_to(self, next_: FallbackChargebackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback chargeback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(float(self.starts_at) - float(self.watermark), 2)

    def copy(self) -> FallbackChargebackBaseline:
        return FallbackChargebackBaseline(
            code=self.code,
            name=self.name,
            label=self.label,
            watermark=self.watermark,
            currency=self.currency,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_chargeback_baseline(code: str, name: str) -> FallbackChargebackBaseline:
    """Starts a fallback chargeback baseline in status idle."""
    return FallbackChargebackBaseline(
        code=code,
        name=name,
        label="",
        watermark=0,
        currency="",
        starts_at=0,
        status=FallbackChargebackBaselineStatus.IDLE,
    )


class FallbackChargebackBaselineRule(Protocol):
    """A rule a fallback chargeback baseline must pass. Check returns its problems, or none."""

    def check(self, item: FallbackChargebackBaseline) -> list[str]: ...


@dataclass
class FallbackChargebackBaselineCodeLengthRule:
    max_length: int

    def check(self, item: FallbackChargebackBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackChargebackBaselineLabelLengthRule:
    max_length: int

    def check(self, item: FallbackChargebackBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackChargebackBaselineRequiredNameRule:
    message: str

    def check(self, item: FallbackChargebackBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackBaselineRequiredCurrencyRule:
    message: str

    def check(self, item: FallbackChargebackBaseline) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackBaselineCodePrefixRule:
    prefix: str

    def check(self, item: FallbackChargebackBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackChargebackBaselineValidator:
    """Runs every rule of a fallback chargeback baseline."""

    rules: list[FallbackChargebackBaselineRule]

    def validate(self, item: FallbackChargebackBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackChargebackBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackChargebackBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_chargeback_baseline_validator() -> FallbackChargebackBaselineValidator:
    return FallbackChargebackBaselineValidator(
        rules=[FallbackChargebackBaselineCodeLengthRule(max_length=255), FallbackChargebackBaselineLabelLengthRule(max_length=64), FallbackChargebackBaselineRequiredNameRule(message="fallback chargeback baseline needs a value"), FallbackChargebackBaselineRequiredCurrencyRule(message="fallback chargeback baseline needs an entry"), FallbackChargebackBaselineCodePrefixRule(prefix="OPS")],
    )


class FallbackChargebackBaselineStore(Protocol):
    """Keeps fallback chargeback baselines by code."""

    def find(self, code: str) -> FallbackChargebackBaseline | None: ...

    def save(self, item: FallbackChargebackBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackChargebackBaseline]: ...


@dataclass
class MemoryFallbackChargebackBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackChargebackBaseline]
    order: list[str]

    def find(self, code: str) -> FallbackChargebackBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackChargebackBaseline) -> None:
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

    def list(self) -> list[FallbackChargebackBaseline]:
        out: list[FallbackChargebackBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_chargeback_baseline_store() -> FallbackChargebackBaselineStore:
    return MemoryFallbackChargebackBaselineStore(items={}, order=[])


@dataclass
class CachedFallbackChargebackBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackChargebackBaselineStore
    entries: dict[str, FallbackChargebackBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackChargebackBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackChargebackBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackChargebackBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackChargebackBaseline]:
        return self.inner.list()


def new_cached_fallback_chargeback_baseline_store(
    inner: MemoryFallbackChargebackBaselineStore,
    ttl: int,
    clock: Clock,
) -> FallbackChargebackBaselineStore:
    return CachedFallbackChargebackBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackChargebackBaselineQuery:
    """Selects fallback chargeback baselines. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackChargebackBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackChargebackBaseline]) -> list[FallbackChargebackBaseline]:
        matched: list[FallbackChargebackBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_chargeback_baselines(
    store: FallbackChargebackBaselineStore,
    query: FallbackChargebackBaselineQuery,
) -> list[FallbackChargebackBaseline]:
    return query.apply(store.list())


class FallbackChargebackBaselineModifier(Protocol):
    """One step of the fallback chargeback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackChargebackBaseline, value: float) -> float: ...


@dataclass
class NameFallbackChargebackBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackChargebackBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackChargebackBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackChargebackBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackChargebackBaselineStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: FallbackChargebackBaseline, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumFallbackChargebackBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackChargebackBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackChargebackBaselineEngine:
    """Runs the fallback chargeback baseline steps in order and keeps a trace of each."""

    steps: list[FallbackChargebackBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackChargebackBaseline) -> float:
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

    def evaluate_all(self, items: list[FallbackChargebackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_chargeback_baseline_engine() -> FallbackChargebackBaselineEngine:
    return FallbackChargebackBaselineEngine(
        steps=[NameFallbackChargebackBaselineAdjuster(factors={"south": 1.26}), RoundingFallbackChargebackBaselineAdjuster(step=0.5), FallbackChargebackBaselineStartsAtOffsetAdjuster(weight=0.47), MinimumFallbackChargebackBaselineAdjuster(minimum=19.0)],
        trace=[],
        floor=2.9,
        ceiling=76670.9,
    )


@dataclass
class FallbackChargebackBaselineReport:
    """Totals of fallback chargeback baselines by name."""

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


def build_fallback_chargeback_baseline_report(
    title: str,
    items: list[FallbackChargebackBaseline],
    clock: Clock,
) -> FallbackChargebackBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackChargebackBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackChargebackBaselineService:
    """Moves fallback chargeback baselines through their life cycle and keeps a journal of what it did."""

    store: FallbackChargebackBaselineStore
    validator: FallbackChargebackBaselineValidator
    clock: Clock
    journal: list[str]
    engine: FallbackChargebackBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback chargeback baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackChargebackBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback chargeback baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackChargebackBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback chargeback baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_chargeback_baseline_service(
    store: FallbackChargebackBaselineStore,
    clock: Clock,
) -> FallbackChargebackBaselineService:
    return FallbackChargebackBaselineService(
        store=store,
        validator=default_fallback_chargeback_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_chargeback_baseline_engine(),
    )


def merge_fallback_chargeback_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_chargeback_baseline_code(code: str) -> str:
    """Puts a fallback chargeback baseline code in its canonical FCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCB-"):
        return clean
    return f"FCB-{clean.replace(' ', '-')}"
