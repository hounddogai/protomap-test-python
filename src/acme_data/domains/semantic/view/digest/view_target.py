"""View targets: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.tier.default_join_path_rollup import default_join_path_rollup_weight
from acme_data.domains.semantic.join_path.tier.join_path_tier import JoinPathTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewTargetStatus(StrEnum):
    """Where a view target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewTarget:
    """One view target, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    timezone: str
    budget: float
    status: ViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewTargetStatus) -> bool:
        match self.status:
            case ViewTargetStatus.IDLE:
                return next_ == ViewTargetStatus.READY or next_ == ViewTargetStatus.STOPPED
            case ViewTargetStatus.WARMING:
                match next_:
                    case ViewTargetStatus.DRAINING | ViewTargetStatus.STOPPED:
                        return True
                return False
            case ViewTargetStatus.READY:
                return next_ == ViewTargetStatus.DRAINING
            case ViewTargetStatus.DRAINING:
                match next_:
                    case ViewTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> ViewTarget:
        return ViewTarget(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_target(code: str, name: str) -> ViewTarget:
    """Starts a view target in status idle."""
    return ViewTarget(code=code, name=name, dataset_id="", timezone="", budget=0.0, status=ViewTargetStatus.IDLE)


class ViewTargetRule(Protocol):
    """A rule a view target must pass. Check returns its problems, or none."""

    def check(self, item: ViewTarget) -> list[str]: ...


@dataclass
class ViewTargetCodeLengthRule:
    max_length: int

    def check(self, item: ViewTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewTargetTimezoneLengthRule:
    max_length: int

    def check(self, item: ViewTarget) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewTargetNameLengthRule:
    max_length: int

    def check(self, item: ViewTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewTargetRequiredTimezoneRule:
    message: str

    def check(self, item: ViewTarget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewTargetValidator:
    """Runs every rule of a view target."""

    rules: list[ViewTargetRule]

    def validate(self, item: ViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_target_validator() -> ViewTargetValidator:
    return ViewTargetValidator(
        rules=[ViewTargetCodeLengthRule(max_length=255), ViewTargetTimezoneLengthRule(max_length=86400), ViewTargetNameLengthRule(max_length=1000), ViewTargetRequiredTimezoneRule(message="view target needs an entry")],
    )


class ViewTargetStore(Protocol):
    """Keeps view targets by code."""

    def find(self, code: str) -> ViewTarget | None: ...

    def save(self, item: ViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewTarget]: ...


@dataclass
class MemoryViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewTarget]
    order: list[str]

    def find(self, code: str) -> ViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewTarget) -> None:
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

    def list(self) -> list[ViewTarget]:
        out: list[ViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_target_store() -> ViewTargetStore:
    return MemoryViewTargetStore(items={}, order=[])


@dataclass
class CachedViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewTargetStore
    entries: dict[str, ViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewTarget]:
        return self.inner.list()


def new_cached_view_target_store(inner: MemoryViewTargetStore, ttl: int, clock: Clock) -> ViewTargetStore:
    return CachedViewTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewTargetQuery:
    """Selects view targets. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewTarget]) -> list[ViewTarget]:
        matched: list[ViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_targets(store: ViewTargetStore, query: ViewTargetQuery) -> list[ViewTarget]:
    return query.apply(store.list())


class ViewTargetFactor(Protocol):
    """One step of the view target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewTarget, value: float) -> float: ...


@dataclass
class TieredViewTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameViewTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ViewTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingViewTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumViewTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedViewTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapViewTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ViewTargetEngine:
    """Runs the view target steps in order and keeps a trace of each."""

    steps: list[ViewTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewTarget) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ViewTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_target_engine(flags: Registry) -> ViewTargetEngine:
    return ViewTargetEngine(
        steps=[TieredViewTargetAdjuster(bounds=[3503.0, 9517.0], rates=[1.01, 0.95]), NameViewTargetAdjuster(factors={"retail": 1.23, "south": 0.98, "online": 1.11}), RoundingViewTargetAdjuster(step=0.5), MinimumViewTargetAdjuster(minimum=41.8), FlaggedViewTargetAdjuster(flags=flags, flag="view-target-legacy", percent=3.1), CapViewTargetAdjuster(cap=38756.0)],
        trace=[],
        floor=0.2,
        ceiling=8301.5,
    )


@dataclass
class ViewTargetView:
    """How screens and exports show a view target."""

    code_text: str
    name: str
    dataset_id: str
    timezone: str
    budget: str
    status_label: str


def to_view_target_view(item: ViewTarget) -> ViewTargetView:
    return ViewTargetView(
        code_text=truncate(item.code, 40),
        name=truncate(item.name, 40),
        dataset_id=item.dataset_id,
        timezone=item.timezone,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_view_target_views(items: list[ViewTarget]) -> list[ViewTargetView]:
    views: list[ViewTargetView] = []
    for item in items:
        views.append(to_view_target_view(item))
    return views


def sum_view_target_view(view: ViewTargetView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


@dataclass
class ViewTargetReport:
    """Totals of view targets by name."""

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


def build_view_target_report(title: str, items: list[ViewTarget], clock: Clock) -> ViewTargetReport:
    groups: dict[str, list[ViewTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewTargetManager:
    """Moves view targets through their life cycle and keeps a journal of what it did."""

    store: ViewTargetStore
    validator: ViewTargetValidator
    clock: Clock
    journal: list[str]
    engine: ViewTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_view_target_manager(store: ViewTargetStore, clock: Clock, flags: Registry) -> ViewTargetManager:
    return ViewTargetManager(
        store=store,
        validator=default_view_target_validator(),
        clock=clock,
        journal=[],
        engine=default_view_target_engine(flags),
    )


def view_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def view_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_view_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_join_path_tiers_for_target(items: list[JoinPathTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_view_targets_from_tier(items: list[JoinPathTier]) -> list[ViewTarget]:
    out: list[ViewTarget] = []
    for item in items:
        derived = new_view_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_view_target(item: ViewTarget) -> float:
    return default_join_path_rollup_weight(6, True)
