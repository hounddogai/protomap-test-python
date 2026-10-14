"""Idle cluster groups: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterGroupStatus(StrEnum):
    """Where a idle cluster group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterGroup:
    """A idle cluster group. Its code is unique within a tenant."""

    code: str
    label: str
    attributes: dict[str, str]
    priority: int
    title: str
    name: str
    status: IdleClusterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterGroupStatus) -> bool:
        match self.status:
            case IdleClusterGroupStatus.NEW:
                return next_ == IdleClusterGroupStatus.QUEUED or next_ == IdleClusterGroupStatus.RUNNING
            case IdleClusterGroupStatus.QUEUED:
                match next_:
                    case IdleClusterGroupStatus.RUNNING | IdleClusterGroupStatus.DONE:
                        return True
                return False
            case IdleClusterGroupStatus.RUNNING:
                return next_ == IdleClusterGroupStatus.DONE or next_ == IdleClusterGroupStatus.FAILED
            case IdleClusterGroupStatus.DONE:
                return next_ == IdleClusterGroupStatus.FAILED
        return False

    def move_to(self, next_: IdleClusterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> IdleClusterGroup:
        return IdleClusterGroup(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            priority=self.priority,
            title=self.title,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_group(code: str, label: str) -> IdleClusterGroup:
    """Starts a idle cluster group in status new."""
    return IdleClusterGroup(
        code=code,
        label=label,
        attributes={},
        priority=0,
        title="",
        name="",
        status=IdleClusterGroupStatus.NEW,
    )


class IdleClusterGroupRule(Protocol):
    """A rule a idle cluster group must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterGroup) -> list[str]: ...


@dataclass
class IdleClusterGroupRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterGroupRequiredNameRule:
    message: str

    def check(self, item: IdleClusterGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterGroupCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterGroupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterGroup) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterGroupValidator:
    """Runs every rule of a idle cluster group."""

    rules: list[IdleClusterGroupRule]

    def validate(self, item: IdleClusterGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_group_validator() -> IdleClusterGroupValidator:
    return IdleClusterGroupValidator(
        rules=[IdleClusterGroupRequiredTitleRule(message="idle cluster group needs a value"), IdleClusterGroupRequiredNameRule(message="idle cluster group needs an entry"), IdleClusterGroupCodeLengthRule(max_length=1000), IdleClusterGroupPriorityRangeRule(min=120, max=255)],
    )


class IdleClusterGroupStore(Protocol):
    """Keeps idle cluster groups by code."""

    def find(self, code: str) -> IdleClusterGroup | None: ...

    def save(self, item: IdleClusterGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterGroup]: ...


@dataclass
class MemoryIdleClusterGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterGroup]
    order: list[str]

    def find(self, code: str) -> IdleClusterGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterGroup) -> None:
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

    def list(self) -> list[IdleClusterGroup]:
        out: list[IdleClusterGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_group_store() -> IdleClusterGroupStore:
    return MemoryIdleClusterGroupStore(items={}, order=[])


@dataclass
class CachedIdleClusterGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterGroupStore
    entries: dict[str, IdleClusterGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterGroup]:
        return self.inner.list()


def new_cached_idle_cluster_group_store(
    inner: MemoryIdleClusterGroupStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterGroupStore:
    return CachedIdleClusterGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterGroupQuery:
    """Selects idle cluster groups. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterGroup]) -> list[IdleClusterGroup]:
        matched: list[IdleClusterGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_groups(store: IdleClusterGroupStore, query: IdleClusterGroupQuery) -> list[IdleClusterGroup]:
    return query.apply(store.list())


class IdleClusterGroupModifier(Protocol):
    """One step of the idle cluster group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterGroup, value: float) -> float: ...


@dataclass
class LabelIdleClusterGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IdleClusterGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingIdleClusterGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedIdleClusterGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIdleClusterGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredIdleClusterGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterGroupEngine:
    """Runs the idle cluster group steps in order and keeps a trace of each."""

    steps: list[IdleClusterGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterGroup) -> float:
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

    def evaluate_all(self, items: list[IdleClusterGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_group_engine(flags: Registry) -> IdleClusterGroupEngine:
    return IdleClusterGroupEngine(
        steps=[LabelIdleClusterGroupAdjuster(factors={"south": 1.13, "retail": 1.2}), RoundingIdleClusterGroupAdjuster(step=0.25), FlaggedIdleClusterGroupAdjuster(flags=flags, flag="idle-cluster-group-manual", percent=0.9), MinimumIdleClusterGroupAdjuster(minimum=2.6), TieredIdleClusterGroupAdjuster(bounds=[4425.0, 7528.0], rates=[1.1, 0.95])],
        trace=[],
        floor=3.4,
        ceiling=92858.8,
    )


@dataclass
class IdleClusterGroupView:
    """How screens and exports show a idle cluster group."""

    code: str
    label: str
    priority: str
    title_text: str
    name: str
    status_label: str


def to_idle_cluster_group_view(item: IdleClusterGroup) -> IdleClusterGroupView:
    return IdleClusterGroupView(
        code=truncate(item.code, 64),
        label=item.label,
        priority=str(item.priority),
        title_text=item.title,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_group_views(items: list[IdleClusterGroup]) -> list[IdleClusterGroupView]:
    views: list[IdleClusterGroupView] = []
    for item in items:
        views.append(to_idle_cluster_group_view(item))
    return views


def sum_idle_cluster_group_view(view: IdleClusterGroupView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class IdleClusterGroupReport:
    """Totals of idle cluster groups by label."""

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


def build_idle_cluster_group_report(
    title: str,
    items: list[IdleClusterGroup],
    clock: Clock,
) -> IdleClusterGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterGroupDesk:
    """Moves idle cluster groups through their life cycle and keeps a journal of what it did."""

    store: IdleClusterGroupStore
    validator: IdleClusterGroupValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster group {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_idle_cluster_group_desk(
    store: IdleClusterGroupStore,
    clock: Clock,
    flags: Registry,
) -> IdleClusterGroupDesk:
    return IdleClusterGroupDesk(
        store=store,
        validator=default_idle_cluster_group_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_group_engine(flags),
    )


def probe_idle_cluster_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_idle_cluster_group_code(code: str) -> str:
    """Puts a idle cluster group code in its canonical ICG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICG-"):
        return clean
    return f"ICG-{clean.replace(' ', '-')}"
