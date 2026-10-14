"""Rolling masking rule ledgers: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingMaskingRuleLedgerStatus(StrEnum):
    """Where a rolling masking rule ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingMaskingRuleLedger:
    """A rolling masking rule ledger as the masking rule team keeps it."""

    code: str
    title: str
    dataset_id: str
    watermark: int
    row_count: int
    ratio: float
    updated_at: int
    model_id: str
    status: RollingMaskingRuleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMaskingRuleLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingMaskingRuleLedgerStatus) -> bool:
        match self.status:
            case RollingMaskingRuleLedgerStatus.DRAFT:
                match next_:
                    case RollingMaskingRuleLedgerStatus.ACTIVE:
                        return True
                return False
            case RollingMaskingRuleLedgerStatus.PENDING:
                match next_:
                    case RollingMaskingRuleLedgerStatus.CLOSED:
                        return True
                return False
            case RollingMaskingRuleLedgerStatus.ACTIVE:
                return next_ == RollingMaskingRuleLedgerStatus.CLOSED
            case RollingMaskingRuleLedgerStatus.SUSPENDED:
                return next_ == RollingMaskingRuleLedgerStatus.CLOSED
        return False

    def move_to(self, next_: RollingMaskingRuleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling masking rule ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling masking rule ledger'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.row_count) * float(self.updated_at), 2)

    def copy(self) -> RollingMaskingRuleLedger:
        return RollingMaskingRuleLedger(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            row_count=self.row_count,
            ratio=self.ratio,
            updated_at=self.updated_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_masking_rule_ledger(code: str, title: str) -> RollingMaskingRuleLedger:
    """Starts a rolling masking rule ledger in status draft."""
    return RollingMaskingRuleLedger(
        code=code,
        title=title,
        dataset_id="",
        watermark=0,
        row_count=0,
        ratio=0.0,
        updated_at=0,
        model_id="",
        status=RollingMaskingRuleLedgerStatus.DRAFT,
    )


class RollingMaskingRuleLedgerRule(Protocol):
    """A rule a rolling masking rule ledger must pass. Check returns its problems, or none."""

    def check(self, item: RollingMaskingRuleLedger) -> list[str]: ...


@dataclass
class RollingMaskingRuleLedgerTitleLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RollingMaskingRuleLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMaskingRuleLedgerRequiredDatasetIdRule:
    message: str

    def check(self, item: RollingMaskingRuleLedger) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMaskingRuleLedgerModelIdLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleLedger) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleLedgerWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingMaskingRuleLedger) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RollingMaskingRuleLedgerValidator:
    """Runs every rule of a rolling masking rule ledger."""

    rules: list[RollingMaskingRuleLedgerRule]

    def validate(self, item: RollingMaskingRuleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMaskingRuleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMaskingRuleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_masking_rule_ledger_validator() -> RollingMaskingRuleLedgerValidator:
    return RollingMaskingRuleLedgerValidator(
        rules=[RollingMaskingRuleLedgerTitleLengthRule(max_length=80), RollingMaskingRuleLedgerCodePrefixRule(prefix="OPS"), RollingMaskingRuleLedgerRequiredDatasetIdRule(message="rolling masking rule ledger needs this field"), RollingMaskingRuleLedgerModelIdLengthRule(max_length=86400), RollingMaskingRuleLedgerWatermarkRangeRule(min=255, max=3600)],
    )


class RollingMaskingRuleLedgerStore(Protocol):
    """Keeps rolling masking rule ledgers by code."""

    def find(self, code: str) -> RollingMaskingRuleLedger | None: ...

    def save(self, item: RollingMaskingRuleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMaskingRuleLedger]: ...


@dataclass
class MemoryRollingMaskingRuleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMaskingRuleLedger]
    order: list[str]

    def find(self, code: str) -> RollingMaskingRuleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMaskingRuleLedger) -> None:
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

    def list(self) -> list[RollingMaskingRuleLedger]:
        out: list[RollingMaskingRuleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_masking_rule_ledger_store() -> RollingMaskingRuleLedgerStore:
    return MemoryRollingMaskingRuleLedgerStore(items={}, order=[])


@dataclass
class CachedRollingMaskingRuleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMaskingRuleLedgerStore
    entries: dict[str, RollingMaskingRuleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMaskingRuleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMaskingRuleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMaskingRuleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMaskingRuleLedger]:
        return self.inner.list()


def new_cached_rolling_masking_rule_ledger_store(
    inner: MemoryRollingMaskingRuleLedgerStore,
    ttl: int,
    clock: Clock,
) -> RollingMaskingRuleLedgerStore:
    return CachedRollingMaskingRuleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMaskingRuleLedgerQuery:
    """Selects rolling masking rule ledgers. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMaskingRuleLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMaskingRuleLedger]) -> list[RollingMaskingRuleLedger]:
        matched: list[RollingMaskingRuleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_masking_rule_ledgers(
    store: RollingMaskingRuleLedgerStore,
    query: RollingMaskingRuleLedgerQuery,
) -> list[RollingMaskingRuleLedger]:
    return query.apply(store.list())


class RollingMaskingRuleLedgerAdjuster(Protocol):
    """One step of the rolling masking rule ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float: ...


@dataclass
class TitleRollingMaskingRuleLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingMaskingRuleLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingMaskingRuleLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingMaskingRuleLedgerUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class FlaggedRollingMaskingRuleLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingMaskingRuleLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingMaskingRuleLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingMaskingRuleLedgerEngine:
    """Runs the rolling masking rule ledger steps in order and keeps a trace of each."""

    steps: list[RollingMaskingRuleLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingMaskingRuleLedger) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[RollingMaskingRuleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_masking_rule_ledger_engine(flags: Registry) -> RollingMaskingRuleLedgerEngine:
    return RollingMaskingRuleLedgerEngine(
        steps=[TitleRollingMaskingRuleLedgerAdjuster(factors={"east": 0.92, "central": 1.25}), PercentRollingMaskingRuleLedgerAdjuster(percent=-17.2), TieredRollingMaskingRuleLedgerAdjuster(bounds=[466.0, 5507.0, 8495.0], rates=[1.14, 1.16, 1.17]), RollingMaskingRuleLedgerUpdatedAtOffsetAdjuster(weight=1.8), FlaggedRollingMaskingRuleLedgerAdjuster(flags=flags, flag="rolling-masking-rule-ledger-primary", percent=-3.1), RoundingRollingMaskingRuleLedgerAdjuster(step=0.5)],
        trace=[],
        floor=3.6,
        ceiling=68084.9,
    )


@dataclass
class RollingMaskingRuleLedgerReport:
    """Totals of rolling masking rule ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_masking_rule_ledger_report(
    title: str,
    items: list[RollingMaskingRuleLedger],
    clock: Clock,
) -> RollingMaskingRuleLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingMaskingRuleLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingMaskingRuleLedgerCoordinator:
    """Moves rolling masking rule ledgers through their life cycle and keeps a journal of what it did."""

    store: RollingMaskingRuleLedgerStore
    validator: RollingMaskingRuleLedgerValidator
    clock: Clock
    journal: list[str]
    engine: RollingMaskingRuleLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling masking rule ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMaskingRuleLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling masking rule ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMaskingRuleLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling masking rule ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_masking_rule_ledger_coordinator(
    store: RollingMaskingRuleLedgerStore,
    clock: Clock,
    flags: Registry,
) -> RollingMaskingRuleLedgerCoordinator:
    return RollingMaskingRuleLedgerCoordinator(
        store=store,
        validator=default_rolling_masking_rule_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_masking_rule_ledger_engine(flags),
    )


def normalize_rolling_masking_rule_ledger_code(code: str) -> str:
    """Puts a rolling masking rule ledger code in its canonical RMRL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMRL-"):
        return clean
    return f"RMRL-{clean.replace(' ', '-')}"


def classify_rolling_masking_rule_ledger(score: float) -> str:
    """Names the band a rolling masking rule ledger score falls in."""
    if score < 15.7:
        return "low"
    if score < 85.2:
        return "critical"
    if score < 94.4:
        return "ok"
    return "minimal"
