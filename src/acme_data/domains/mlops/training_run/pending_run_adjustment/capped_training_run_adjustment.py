"""Capped training run adjustments: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedTrainingRunAdjustmentStatus(StrEnum):
    """Where a capped training run adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedTrainingRunAdjustment:
    """The record of a capped training run adjustment and its current status."""

    code: str
    name: str
    approved: bool
    contact_email: str
    updated_at: int
    discount: float
    watermark: int
    timezone: str
    status: CappedTrainingRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTrainingRunAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedTrainingRunAdjustmentStatus) -> bool:
        match self.status:
            case CappedTrainingRunAdjustmentStatus.PROPOSED:
                return next_ == CappedTrainingRunAdjustmentStatus.REJECTED or next_ == CappedTrainingRunAdjustmentStatus.WITHDRAWN
            case CappedTrainingRunAdjustmentStatus.APPROVED:
                match next_:
                    case CappedTrainingRunAdjustmentStatus.REJECTED | CappedTrainingRunAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case CappedTrainingRunAdjustmentStatus.REJECTED:
                match next_:
                    case CappedTrainingRunAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedTrainingRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped training run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'capped training run adjustment'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.discount * float(self.updated_at), 2)

    def copy(self) -> CappedTrainingRunAdjustment:
        return CappedTrainingRunAdjustment(
            code=self.code,
            name=self.name,
            approved=self.approved,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            discount=self.discount,
            watermark=self.watermark,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_training_run_adjustment(code: str, name: str) -> CappedTrainingRunAdjustment:
    """Starts a capped training run adjustment in status proposed."""
    return CappedTrainingRunAdjustment(
        code=code,
        name=name,
        approved=False,
        contact_email="",
        updated_at=0,
        discount=0.0,
        watermark=0,
        timezone="",
        status=CappedTrainingRunAdjustmentStatus.PROPOSED,
    )


class CappedTrainingRunAdjustmentRule(Protocol):
    """A rule a capped training run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]: ...


@dataclass
class CappedTrainingRunAdjustmentWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CappedTrainingRunAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedTrainingRunAdjustmentTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunAdjustmentContactEmailLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunAdjustmentRequiredNameRule:
    message: str

    def check(self, item: CappedTrainingRunAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTrainingRunAdjustmentValidator:
    """Runs every rule of a capped training run adjustment."""

    rules: list[CappedTrainingRunAdjustmentRule]

    def validate(self, item: CappedTrainingRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTrainingRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTrainingRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_training_run_adjustment_validator() -> CappedTrainingRunAdjustmentValidator:
    return CappedTrainingRunAdjustmentValidator(
        rules=[CappedTrainingRunAdjustmentWatermarkRangeRule(min=32, max=120), CappedTrainingRunAdjustmentCodePrefixRule(prefix="Q"), CappedTrainingRunAdjustmentTimezoneLengthRule(max_length=120), CappedTrainingRunAdjustmentNameLengthRule(max_length=120), CappedTrainingRunAdjustmentContactEmailLengthRule(max_length=255), CappedTrainingRunAdjustmentRequiredNameRule(message="capped training run adjustment needs this field")],
    )


class CappedTrainingRunAdjustmentStore(Protocol):
    """Keeps capped training run adjustments by code."""

    def find(self, code: str) -> CappedTrainingRunAdjustment | None: ...

    def save(self, item: CappedTrainingRunAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTrainingRunAdjustment]: ...


@dataclass
class MemoryCappedTrainingRunAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTrainingRunAdjustment]
    order: list[str]

    def find(self, code: str) -> CappedTrainingRunAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTrainingRunAdjustment) -> None:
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

    def list(self) -> list[CappedTrainingRunAdjustment]:
        out: list[CappedTrainingRunAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_training_run_adjustment_store() -> CappedTrainingRunAdjustmentStore:
    return MemoryCappedTrainingRunAdjustmentStore(items={}, order=[])


@dataclass
class CachedCappedTrainingRunAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTrainingRunAdjustmentStore
    entries: dict[str, CappedTrainingRunAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTrainingRunAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTrainingRunAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTrainingRunAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTrainingRunAdjustment]:
        return self.inner.list()


def new_cached_capped_training_run_adjustment_store(
    inner: MemoryCappedTrainingRunAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> CappedTrainingRunAdjustmentStore:
    return CachedCappedTrainingRunAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTrainingRunAdjustmentQuery:
    """Selects capped training run adjustments. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTrainingRunAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTrainingRunAdjustment]) -> list[CappedTrainingRunAdjustment]:
        matched: list[CappedTrainingRunAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_training_run_adjustments(
    store: CappedTrainingRunAdjustmentStore,
    query: CappedTrainingRunAdjustmentQuery,
) -> list[CappedTrainingRunAdjustment]:
    return query.apply(store.list())


class CappedTrainingRunAdjustmentStep(Protocol):
    """One step of the capped training run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedTrainingRunAdjustment, value: float) -> float: ...


@dataclass
class TieredCappedTrainingRunAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedTrainingRunAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedTrainingRunAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedTrainingRunAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedTrainingRunAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedTrainingRunAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedTrainingRunAdjustmentEngine:
    """Runs the capped training run adjustment steps in order and keeps a trace of each."""

    steps: list[CappedTrainingRunAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedTrainingRunAdjustment) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CappedTrainingRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_training_run_adjustment_engine(flags: Registry) -> CappedTrainingRunAdjustmentEngine:
    return CappedTrainingRunAdjustmentEngine(
        steps=[TieredCappedTrainingRunAdjustmentAdjuster(bounds=[3570.0, 7614.0, 8296.0], rates=[0.93, 0.9, 0.95]), FlaggedCappedTrainingRunAdjustmentAdjuster(flags=flags, flag="capped-training-run-adjustment-weighted", percent=1.2), MinimumCappedTrainingRunAdjustmentAdjuster(minimum=15.9)],
        trace=[],
        floor=4.6,
        ceiling=50331.4,
    )


@dataclass
class CappedTrainingRunAdjustmentReport:
    """Totals of capped training run adjustments by name."""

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


def build_capped_training_run_adjustment_report(
    title: str,
    items: list[CappedTrainingRunAdjustment],
    clock: Clock,
) -> CappedTrainingRunAdjustmentReport:
    groups: dict[str, list[CappedTrainingRunAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedTrainingRunAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return CappedTrainingRunAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedTrainingRunAdjustmentDesk:
    """Moves capped training run adjustments through their life cycle and keeps a journal of what it did."""

    store: CappedTrainingRunAdjustmentStore
    validator: CappedTrainingRunAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: CappedTrainingRunAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped training run adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedTrainingRunAdjustmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped training run adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedTrainingRunAdjustmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped training run adjustment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_training_run_adjustment_desk(
    store: CappedTrainingRunAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> CappedTrainingRunAdjustmentDesk:
    return CappedTrainingRunAdjustmentDesk(
        store=store,
        validator=default_capped_training_run_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_training_run_adjustment_engine(flags),
    )


def normalize_capped_training_run_adjustment_code(code: str) -> str:
    """Puts a capped training run adjustment code in its canonical CTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTRA-"):
        return clean
    return f"CTRA-{clean.replace(' ', '-')}"


def probe_capped_training_run_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-training-run-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_training_run_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_capped_training_run_adjustment(score: float) -> str:
    """Names the band a capped training run adjustment score falls in."""
    if score < 13.8:
        return "medium"
    if score < 94.3:
        return "ok"
    if score < 98.4:
        return "high"
    return "elevated"
