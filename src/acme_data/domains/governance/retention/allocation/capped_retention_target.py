"""Capped retention targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedRetentionTargetStatus(StrEnum):
    """Where a capped retention target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedRetentionTarget:
    """One capped retention target, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    label: str
    model_id: str
    maximum: float
    created_at: int
    active: bool
    status: CappedRetentionTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRetentionTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedRetentionTargetStatus) -> bool:
        match self.status:
            case CappedRetentionTargetStatus.NEW:
                return next_ == CappedRetentionTargetStatus.DONE
            case CappedRetentionTargetStatus.QUEUED:
                match next_:
                    case CappedRetentionTargetStatus.DONE | CappedRetentionTargetStatus.FAILED:
                        return True
                return False
            case CappedRetentionTargetStatus.RUNNING:
                match next_:
                    case CappedRetentionTargetStatus.DONE | CappedRetentionTargetStatus.FAILED:
                        return True
                return False
            case CappedRetentionTargetStatus.DONE:
                match next_:
                    case CappedRetentionTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRetentionTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped retention target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.window_days) - self.maximum, 2)

    def copy(self) -> CappedRetentionTarget:
        return CappedRetentionTarget(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            label=self.label,
            model_id=self.model_id,
            maximum=self.maximum,
            created_at=self.created_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_retention_target(code: str, title: str) -> CappedRetentionTarget:
    """Starts a capped retention target in status new."""
    return CappedRetentionTarget(
        code=code,
        title=title,
        window_days=0,
        label="",
        model_id="",
        maximum=0.0,
        created_at=0,
        active=False,
        status=CappedRetentionTargetStatus.NEW,
    )


class CappedRetentionTargetRule(Protocol):
    """A rule a capped retention target must pass. Check returns its problems, or none."""

    def check(self, item: CappedRetentionTarget) -> list[str]: ...


@dataclass
class CappedRetentionTargetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedRetentionTarget) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRetentionTargetMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedRetentionTarget) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRetentionTargetTitleLengthRule:
    max_length: int

    def check(self, item: CappedRetentionTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRetentionTargetRequiredLabelRule:
    message: str

    def check(self, item: CappedRetentionTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRetentionTargetValidator:
    """Runs every rule of a capped retention target."""

    rules: list[CappedRetentionTargetRule]

    def validate(self, item: CappedRetentionTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRetentionTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRetentionTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_retention_target_validator() -> CappedRetentionTargetValidator:
    return CappedRetentionTargetValidator(
        rules=[CappedRetentionTargetCreatedAtRangeRule(min=64, max=255), CappedRetentionTargetMaximumRangeRule(min=3.2, max=3497.7), CappedRetentionTargetTitleLengthRule(max_length=80), CappedRetentionTargetRequiredLabelRule(message="capped retention target needs an entry")],
    )


class CappedRetentionTargetStore(Protocol):
    """Keeps capped retention targets by code."""

    def find(self, code: str) -> CappedRetentionTarget | None: ...

    def save(self, item: CappedRetentionTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRetentionTarget]: ...


@dataclass
class MemoryCappedRetentionTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRetentionTarget]
    order: list[str]

    def find(self, code: str) -> CappedRetentionTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRetentionTarget) -> None:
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

    def list(self) -> list[CappedRetentionTarget]:
        out: list[CappedRetentionTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_retention_target_store() -> CappedRetentionTargetStore:
    return MemoryCappedRetentionTargetStore(items={}, order=[])


@dataclass
class CachedCappedRetentionTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRetentionTargetStore
    entries: dict[str, CappedRetentionTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRetentionTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRetentionTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRetentionTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRetentionTarget]:
        return self.inner.list()


def new_cached_capped_retention_target_store(
    inner: MemoryCappedRetentionTargetStore,
    ttl: int,
    clock: Clock,
) -> CappedRetentionTargetStore:
    return CachedCappedRetentionTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRetentionTargetQuery:
    """Selects capped retention targets. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRetentionTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRetentionTarget]) -> list[CappedRetentionTarget]:
        matched: list[CappedRetentionTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_retention_targets(
    store: CappedRetentionTargetStore,
    query: CappedRetentionTargetQuery,
) -> list[CappedRetentionTarget]:
    return query.apply(store.list())


class CappedRetentionTargetStep(Protocol):
    """One step of the capped retention target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRetentionTarget, value: float) -> float: ...


@dataclass
class TieredCappedRetentionTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedRetentionTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedRetentionTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedRetentionTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleCappedRetentionTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedRetentionTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedRetentionTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRetentionTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedRetentionTargetMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: CappedRetentionTarget, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class MinimumCappedRetentionTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedRetentionTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedRetentionTargetEngine:
    """Runs the capped retention target steps in order and keeps a trace of each."""

    steps: list[CappedRetentionTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedRetentionTarget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedRetentionTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_retention_target_engine() -> CappedRetentionTargetEngine:
    return CappedRetentionTargetEngine(
        steps=[TieredCappedRetentionTargetAdjuster(bounds=[2304.0, 4246.0, 6341.0], rates=[1.16, 0.88, 0.81]), RoundingCappedRetentionTargetAdjuster(step=0.1), TitleCappedRetentionTargetAdjuster(factors={"central": 1.29, "east": 1.27}), CapCappedRetentionTargetAdjuster(cap=16735.0), CappedRetentionTargetMaximumOffsetAdjuster(weight=0.92), MinimumCappedRetentionTargetAdjuster(minimum=27.0)],
        trace=[],
        floor=1.3,
        ceiling=26646.9,
    )


@dataclass
class CappedRetentionTargetView:
    """How screens and exports show a capped retention target."""

    code_text: str
    title_text: str
    window_days: str
    label_text: str
    model_id_text: str
    maximum: str
    created_at: str
    active: str
    status_label: str


def to_capped_retention_target_view(item: CappedRetentionTarget) -> CappedRetentionTargetView:
    return CappedRetentionTargetView(
        code_text=item.code,
        title_text=item.title,
        window_days=str(item.window_days),
        label_text=item.label,
        model_id_text=item.model_id,
        maximum=format(item.maximum, ".2f"),
        created_at=str(item.created_at),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_retention_target_views(items: list[CappedRetentionTarget]) -> list[CappedRetentionTargetView]:
    views: list[CappedRetentionTargetView] = []
    for item in items:
        views.append(to_capped_retention_target_view(item))
    return views


def sum_capped_retention_target_view(view: CappedRetentionTargetView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_maximum = float(view.maximum)
    parsed_created_at = int(view.created_at)
    return float(parsed_window_days) + parsed_maximum + float(parsed_created_at)


@dataclass
class CappedRetentionTargetReport:
    """Totals of capped retention targets by title."""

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


def build_capped_retention_target_report(
    title: str,
    items: list[CappedRetentionTarget],
    clock: Clock,
) -> CappedRetentionTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedRetentionTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedRetentionTargetWorkflow:
    """Moves capped retention targets through their life cycle and keeps a journal of what it did."""

    store: CappedRetentionTargetStore
    validator: CappedRetentionTargetValidator
    clock: Clock
    journal: list[str]
    engine: CappedRetentionTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped retention target {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRetentionTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped retention target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRetentionTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped retention target {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_retention_target_workflow(
    store: CappedRetentionTargetStore,
    clock: Clock,
) -> CappedRetentionTargetWorkflow:
    return CappedRetentionTargetWorkflow(
        store=store,
        validator=default_capped_retention_target_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_retention_target_engine(),
    )


def probe_capped_retention_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-retention-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_retention_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68869.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68869.0:
            break
        spent += amount
        accepted += 1
    return accepted
