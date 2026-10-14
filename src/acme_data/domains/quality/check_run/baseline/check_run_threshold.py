"""Check run thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CheckRunThresholdStatus(StrEnum):
    """Where a check run threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CheckRunThreshold:
    """The record of a check run threshold and its current status."""

    code: str
    label: str
    model_id: str
    updated_at: int
    unit: str
    status: CheckRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CheckRunThresholdStatus) -> bool:
        match self.status:
            case CheckRunThresholdStatus.NEW:
                return next_ == CheckRunThresholdStatus.RUNNING or next_ == CheckRunThresholdStatus.FAILED
            case CheckRunThresholdStatus.QUEUED:
                return next_ == CheckRunThresholdStatus.RUNNING or next_ == CheckRunThresholdStatus.DONE
            case CheckRunThresholdStatus.RUNNING:
                return next_ == CheckRunThresholdStatus.DONE
            case CheckRunThresholdStatus.DONE:
                return next_ == CheckRunThresholdStatus.FAILED
        return False

    def move_to(self, next_: CheckRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> CheckRunThreshold:
        return CheckRunThreshold(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            updated_at=self.updated_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_check_run_threshold(code: str, label: str) -> CheckRunThreshold:
    """Starts a check run threshold in status new."""
    return CheckRunThreshold(
        code=code,
        label=label,
        model_id="",
        updated_at=0,
        unit="",
        status=CheckRunThresholdStatus.NEW,
    )


class CheckRunThresholdRule(Protocol):
    """A rule a check run threshold must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunThreshold) -> list[str]: ...


@dataclass
class CheckRunThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunThreshold) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CheckRunThresholdCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunThresholdRequiredLabelRule:
    message: str

    def check(self, item: CheckRunThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunThresholdUnitLengthRule:
    max_length: int

    def check(self, item: CheckRunThreshold) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunThresholdRequiredUnitRule:
    message: str

    def check(self, item: CheckRunThreshold) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunThresholdCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunThresholdValidator:
    """Runs every rule of a check run threshold."""

    rules: list[CheckRunThresholdRule]

    def validate(self, item: CheckRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_threshold_validator() -> CheckRunThresholdValidator:
    return CheckRunThresholdValidator(
        rules=[CheckRunThresholdUpdatedAtRangeRule(min=80, max=120), CheckRunThresholdCodeLengthRule(max_length=86400), CheckRunThresholdRequiredLabelRule(message="check run threshold needs a value"), CheckRunThresholdUnitLengthRule(max_length=16), CheckRunThresholdRequiredUnitRule(message="check run threshold needs this field"), CheckRunThresholdCodePrefixRule(prefix="ACM")],
    )


class CheckRunThresholdStore(Protocol):
    """Keeps check run thresholds by code."""

    def find(self, code: str) -> CheckRunThreshold | None: ...

    def save(self, item: CheckRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunThreshold]: ...


@dataclass
class MemoryCheckRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunThreshold]
    order: list[str]

    def find(self, code: str) -> CheckRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunThreshold) -> None:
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

    def list(self) -> list[CheckRunThreshold]:
        out: list[CheckRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_threshold_store() -> CheckRunThresholdStore:
    return MemoryCheckRunThresholdStore(items={}, order=[])


@dataclass
class CachedCheckRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunThresholdStore
    entries: dict[str, CheckRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunThreshold]:
        return self.inner.list()


def new_cached_check_run_threshold_store(
    inner: MemoryCheckRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> CheckRunThresholdStore:
    return CachedCheckRunThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunThresholdQuery:
    """Selects check run thresholds. Empty fields match all."""

    unit: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunThreshold]) -> list[CheckRunThreshold]:
        matched: list[CheckRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_thresholds(
    store: CheckRunThresholdStore,
    query: CheckRunThresholdQuery,
) -> list[CheckRunThreshold]:
    return query.apply(store.list())


class CheckRunThresholdFactor(Protocol):
    """One step of the check run threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunThreshold, value: float) -> float: ...


@dataclass
class RoundingCheckRunThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CheckRunThresholdUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CheckRunThreshold, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class UnitCheckRunThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CheckRunThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCheckRunThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCheckRunThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCheckRunThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunThresholdEngine:
    """Runs the check run threshold steps in order and keeps a trace of each."""

    steps: list[CheckRunThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CheckRunThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_check_run_threshold_engine(flags: Registry) -> CheckRunThresholdEngine:
    return CheckRunThresholdEngine(
        steps=[RoundingCheckRunThresholdAdjuster(step=0.25), CheckRunThresholdUpdatedAtOffsetAdjuster(weight=1.79), UnitCheckRunThresholdAdjuster(factors={"south": 1.33, "central": 1.06, "north": 1.17}), PercentCheckRunThresholdAdjuster(percent=20.8), MinimumCheckRunThresholdAdjuster(minimum=37.9), FlaggedCheckRunThresholdAdjuster(flags=flags, flag="check-run-threshold-adaptive", percent=-1.6)],
        trace=[],
        floor=3.9,
        ceiling=37721.1,
    )


@dataclass
class CheckRunThresholdView:
    """How screens and exports show a check run threshold."""

    code: str
    label: str
    model_id: str
    updated_at_text: str
    unit: str
    status_label: str


def to_check_run_threshold_view(item: CheckRunThreshold) -> CheckRunThresholdView:
    return CheckRunThresholdView(
        code=item.code,
        label=truncate(item.label, 80),
        model_id=truncate(item.model_id, 80),
        updated_at_text=str(item.updated_at),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_threshold_views(items: list[CheckRunThreshold]) -> list[CheckRunThresholdView]:
    views: list[CheckRunThresholdView] = []
    for item in items:
        views.append(to_check_run_threshold_view(item))
    return views


def sum_check_run_threshold_view(view: CheckRunThresholdView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_updated_at)


@dataclass
class CheckRunThresholdReport:
    """Totals of check run thresholds by unit."""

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


def build_check_run_threshold_report(
    title: str,
    items: list[CheckRunThreshold],
    clock: Clock,
) -> CheckRunThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunThresholdService:
    """Moves check run thresholds through their life cycle and keeps a journal of what it did."""

    store: CheckRunThresholdStore
    validator: CheckRunThresholdValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run threshold {code} not found")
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


def new_check_run_threshold_service(
    store: CheckRunThresholdStore,
    clock: Clock,
    flags: Registry,
) -> CheckRunThresholdService:
    return CheckRunThresholdService(
        store=store,
        validator=default_check_run_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_threshold_engine(flags),
    )


def probe_check_run_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def check_run_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def check_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
