"""Legacy deployment variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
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
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyDeploymentVarianceStatus(StrEnum):
    """Where a legacy deployment variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyDeploymentVariance:
    """A legacy deployment variance as the deployment team keeps it."""

    code: str
    label: str
    sequence: int
    starts_at: int
    visible: bool
    status: LegacyDeploymentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeploymentVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeploymentVarianceStatus) -> bool:
        match self.status:
            case LegacyDeploymentVarianceStatus.IDLE:
                return next_ == LegacyDeploymentVarianceStatus.DRAINING or next_ == LegacyDeploymentVarianceStatus.STOPPED
            case LegacyDeploymentVarianceStatus.WARMING:
                match next_:
                    case LegacyDeploymentVarianceStatus.READY | LegacyDeploymentVarianceStatus.STOPPED:
                        return True
                return False
            case LegacyDeploymentVarianceStatus.READY:
                return next_ == LegacyDeploymentVarianceStatus.DRAINING
            case LegacyDeploymentVarianceStatus.DRAINING:
                return next_ == LegacyDeploymentVarianceStatus.STOPPED
        return False

    def move_to(self, next_: LegacyDeploymentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy deployment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'legacy deployment variance'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.sequence) * float(self.starts_at), 2)

    def copy(self) -> LegacyDeploymentVariance:
        return LegacyDeploymentVariance(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            starts_at=self.starts_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_deployment_variance(code: str, label: str) -> LegacyDeploymentVariance:
    """Starts a legacy deployment variance in status idle."""
    return LegacyDeploymentVariance(
        code=code,
        label=label,
        sequence=0,
        starts_at=0,
        visible=False,
        status=LegacyDeploymentVarianceStatus.IDLE,
    )


class LegacyDeploymentVarianceRule(Protocol):
    """A rule a legacy deployment variance must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeploymentVariance) -> list[str]: ...


@dataclass
class LegacyDeploymentVarianceCodeLengthRule:
    max_length: int

    def check(self, item: LegacyDeploymentVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeploymentVarianceVisibleGuardRule:
    limit: int

    def check(self, item: LegacyDeploymentVariance) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class LegacyDeploymentVarianceLabelLengthRule:
    max_length: int

    def check(self, item: LegacyDeploymentVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeploymentVarianceStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDeploymentVariance) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyDeploymentVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDeploymentVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDeploymentVarianceValidator:
    """Runs every rule of a legacy deployment variance."""

    rules: list[LegacyDeploymentVarianceRule]

    def validate(self, item: LegacyDeploymentVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyDeploymentVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeploymentVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_deployment_variance_validator() -> LegacyDeploymentVarianceValidator:
    return LegacyDeploymentVarianceValidator(
        rules=[LegacyDeploymentVarianceCodeLengthRule(max_length=120), LegacyDeploymentVarianceVisibleGuardRule(limit=1000), LegacyDeploymentVarianceLabelLengthRule(max_length=86400), LegacyDeploymentVarianceStartsAtRangeRule(min=64, max=3600), LegacyDeploymentVarianceCodePrefixRule(prefix="OPS")],
    )


class LegacyDeploymentVarianceStore(Protocol):
    """Keeps legacy deployment variances by code."""

    def find(self, code: str) -> LegacyDeploymentVariance | None: ...

    def save(self, item: LegacyDeploymentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeploymentVariance]: ...


@dataclass
class MemoryLegacyDeploymentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeploymentVariance]
    order: list[str]

    def find(self, code: str) -> LegacyDeploymentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeploymentVariance) -> None:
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

    def list(self) -> list[LegacyDeploymentVariance]:
        out: list[LegacyDeploymentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_deployment_variance_store() -> LegacyDeploymentVarianceStore:
    return MemoryLegacyDeploymentVarianceStore(items={}, order=[])


@dataclass
class CachedLegacyDeploymentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeploymentVarianceStore
    entries: dict[str, LegacyDeploymentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeploymentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeploymentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeploymentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeploymentVariance]:
        return self.inner.list()


def new_cached_legacy_deployment_variance_store(
    inner: MemoryLegacyDeploymentVarianceStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeploymentVarianceStore:
    return CachedLegacyDeploymentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeploymentVarianceQuery:
    """Selects legacy deployment variances. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeploymentVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeploymentVariance]) -> list[LegacyDeploymentVariance]:
        matched: list[LegacyDeploymentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_deployment_variances(
    store: LegacyDeploymentVarianceStore,
    query: LegacyDeploymentVarianceQuery,
) -> list[LegacyDeploymentVariance]:
    return query.apply(store.list())


class LegacyDeploymentVarianceModifier(Protocol):
    """One step of the legacy deployment variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float: ...


@dataclass
class LabelLegacyDeploymentVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyDeploymentVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyDeploymentVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyDeploymentVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyDeploymentVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyDeploymentVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDeploymentVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyDeploymentVarianceEngine:
    """Runs the legacy deployment variance steps in order and keeps a trace of each."""

    steps: list[LegacyDeploymentVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyDeploymentVariance) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[LegacyDeploymentVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_deployment_variance_engine(flags: Registry) -> LegacyDeploymentVarianceEngine:
    return LegacyDeploymentVarianceEngine(
        steps=[LabelLegacyDeploymentVarianceAdjuster(factors={"central": 0.74, "south": 1.35, "north": 1.15}), RoundingLegacyDeploymentVarianceAdjuster(step=0.5), TieredLegacyDeploymentVarianceAdjuster(bounds=[2364.0, 2874.0, 5982.0, 9573.0], rates=[1.09, 1.0, 1.16, 0.98]), FlaggedLegacyDeploymentVarianceAdjuster(flags=flags, flag="legacy-deployment-variance-seasonal", percent=-8.8), CapLegacyDeploymentVarianceAdjuster(cap=2018.0), MinimumLegacyDeploymentVarianceAdjuster(minimum=34.7)],
        trace=[],
        floor=4.2,
        ceiling=81713.5,
    )


@dataclass
class LegacyDeploymentVarianceView:
    """How screens and exports show a legacy deployment variance."""

    code: str
    label: str
    sequence: str
    starts_at_text: str
    visible: str
    status_label: str


def to_legacy_deployment_variance_view(item: LegacyDeploymentVariance) -> LegacyDeploymentVarianceView:
    return LegacyDeploymentVarianceView(
        code=item.code,
        label=truncate(item.label, 120),
        sequence=str(item.sequence),
        starts_at_text=str(item.starts_at),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_deployment_variance_views(
    items: list[LegacyDeploymentVariance],
) -> list[LegacyDeploymentVarianceView]:
    views: list[LegacyDeploymentVarianceView] = []
    for item in items:
        views.append(to_legacy_deployment_variance_view(item))
    return views


def sum_legacy_deployment_variance_view(view: LegacyDeploymentVarianceView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_sequence) + float(parsed_starts_at)


@dataclass
class LegacyDeploymentVarianceReport:
    """Totals of legacy deployment variances by label."""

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


def build_legacy_deployment_variance_report(
    title: str,
    items: list[LegacyDeploymentVariance],
    clock: Clock,
) -> LegacyDeploymentVarianceReport:
    groups: dict[str, list[LegacyDeploymentVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyDeploymentVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return LegacyDeploymentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyDeploymentVarianceService:
    """Moves legacy deployment variances through their life cycle and keeps a journal of what it did."""

    store: LegacyDeploymentVarianceStore
    validator: LegacyDeploymentVarianceValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDeploymentVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy deployment variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDeploymentVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy deployment variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDeploymentVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy deployment variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_deployment_variance_service(
    store: LegacyDeploymentVarianceStore,
    clock: Clock,
    flags: Registry,
) -> LegacyDeploymentVarianceService:
    return LegacyDeploymentVarianceService(
        store=store,
        validator=default_legacy_deployment_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_deployment_variance_engine(flags),
    )


def legacy_deployment_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_deployment_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49032.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49032.0:
            break
        spent += amount
        accepted += 1
    return accepted
