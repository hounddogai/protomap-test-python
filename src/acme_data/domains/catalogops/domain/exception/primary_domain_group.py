"""Primary domain groups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDomainGroupStatus(StrEnum):
    """Where a primary domain group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryDomainGroup:
    """One primary domain group, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    job_id: str
    minimum: float
    window_days: int
    quantity: int
    updated_at: int
    status: PrimaryDomainGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDomainGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDomainGroupStatus) -> bool:
        match self.status:
            case PrimaryDomainGroupStatus.NEW:
                match next_:
                    case PrimaryDomainGroupStatus.RUNNING | PrimaryDomainGroupStatus.DONE:
                        return True
                return False
            case PrimaryDomainGroupStatus.QUEUED:
                match next_:
                    case PrimaryDomainGroupStatus.RUNNING:
                        return True
                return False
            case PrimaryDomainGroupStatus.RUNNING:
                match next_:
                    case PrimaryDomainGroupStatus.DONE | PrimaryDomainGroupStatus.FAILED:
                        return True
                return False
            case PrimaryDomainGroupStatus.DONE:
                return next_ == PrimaryDomainGroupStatus.FAILED
        return False

    def move_to(self, next_: PrimaryDomainGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary domain group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.updated_at) - float(self.window_days), 2)

    def copy(self) -> PrimaryDomainGroup:
        return PrimaryDomainGroup(
            code=self.code,
            name=self.name,
            summary=self.summary,
            job_id=self.job_id,
            minimum=self.minimum,
            window_days=self.window_days,
            quantity=self.quantity,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_domain_group(code: str, name: str) -> PrimaryDomainGroup:
    """Starts a primary domain group in status new."""
    return PrimaryDomainGroup(
        code=code,
        name=name,
        summary="",
        job_id="",
        minimum=0.0,
        window_days=0,
        quantity=0,
        updated_at=0,
        status=PrimaryDomainGroupStatus.NEW,
    )


class PrimaryDomainGroupRule(Protocol):
    """A rule a primary domain group must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDomainGroup) -> list[str]: ...


@dataclass
class PrimaryDomainGroupRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDomainGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDomainGroupUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDomainGroup) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDomainGroupJobIdLengthRule:
    max_length: int

    def check(self, item: PrimaryDomainGroup) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDomainGroupValidator:
    """Runs every rule of a primary domain group."""

    rules: list[PrimaryDomainGroupRule]

    def validate(self, item: PrimaryDomainGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDomainGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDomainGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_domain_group_validator() -> PrimaryDomainGroupValidator:
    return PrimaryDomainGroupValidator(
        rules=[PrimaryDomainGroupRequiredCodeRule(message="primary domain group needs an entry"), PrimaryDomainGroupUpdatedAtRangeRule(min=1000, max=3600), PrimaryDomainGroupJobIdLengthRule(max_length=64)],
    )


class PrimaryDomainGroupStore(Protocol):
    """Keeps primary domain groups by code."""

    def find(self, code: str) -> PrimaryDomainGroup | None: ...

    def save(self, item: PrimaryDomainGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDomainGroup]: ...


@dataclass
class MemoryPrimaryDomainGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDomainGroup]
    order: list[str]

    def find(self, code: str) -> PrimaryDomainGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDomainGroup) -> None:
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

    def list(self) -> list[PrimaryDomainGroup]:
        out: list[PrimaryDomainGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_domain_group_store() -> PrimaryDomainGroupStore:
    return MemoryPrimaryDomainGroupStore(items={}, order=[])


@dataclass
class CachedPrimaryDomainGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDomainGroupStore
    entries: dict[str, PrimaryDomainGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDomainGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDomainGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDomainGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDomainGroup]:
        return self.inner.list()


def new_cached_primary_domain_group_store(
    inner: MemoryPrimaryDomainGroupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDomainGroupStore:
    return CachedPrimaryDomainGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDomainGroupQuery:
    """Selects primary domain groups. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDomainGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDomainGroup]) -> list[PrimaryDomainGroup]:
        matched: list[PrimaryDomainGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_domain_groups(
    store: PrimaryDomainGroupStore,
    query: PrimaryDomainGroupQuery,
) -> list[PrimaryDomainGroup]:
    return query.apply(store.list())


class PrimaryDomainGroupStep(Protocol):
    """One step of the primary domain group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDomainGroup, value: float) -> float: ...


@dataclass
class CapPrimaryDomainGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDomainGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPrimaryDomainGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDomainGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryDomainGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDomainGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryDomainGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDomainGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryDomainGroupEngine:
    """Runs the primary domain group steps in order and keeps a trace of each."""

    steps: list[PrimaryDomainGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryDomainGroup) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[PrimaryDomainGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_domain_group_engine(flags: Registry) -> PrimaryDomainGroupEngine:
    return PrimaryDomainGroupEngine(
        steps=[CapPrimaryDomainGroupAdjuster(cap=3399.0), TieredPrimaryDomainGroupAdjuster(bounds=[3347.0, 6106.0, 8349.0], rates=[1.06, 0.9, 0.84]), FlaggedPrimaryDomainGroupAdjuster(flags=flags, flag="primary-domain-group-seasonal", percent=4.7), PercentPrimaryDomainGroupAdjuster(percent=13.1)],
        trace=[],
        floor=2.1,
        ceiling=75966.5,
    )


@dataclass
class PrimaryDomainGroupView:
    """How screens and exports show a primary domain group."""

    code: str
    name: str
    summary_text: str
    job_id: str
    minimum: str
    window_days_text: str
    quantity: str
    updated_at: str
    status_label: str


def to_primary_domain_group_view(item: PrimaryDomainGroup) -> PrimaryDomainGroupView:
    return PrimaryDomainGroupView(
        code=truncate(item.code, 120),
        name=item.name,
        summary_text=item.summary,
        job_id=item.job_id,
        minimum=format(item.minimum, ".2f"),
        window_days_text=str(item.window_days),
        quantity=str(item.quantity),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_domain_group_views(items: list[PrimaryDomainGroup]) -> list[PrimaryDomainGroupView]:
    views: list[PrimaryDomainGroupView] = []
    for item in items:
        views.append(to_primary_domain_group_view(item))
    return views


def sum_primary_domain_group_view(view: PrimaryDomainGroupView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_window_days = int(view.window_days_text)
    parsed_quantity = int(view.quantity)
    return parsed_minimum + float(parsed_window_days) + float(parsed_quantity)


@dataclass
class PrimaryDomainGroupReport:
    """Totals of primary domain groups by name."""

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


def build_primary_domain_group_report(
    title: str,
    items: list[PrimaryDomainGroup],
    clock: Clock,
) -> PrimaryDomainGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryDomainGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryDomainGroupDesk:
    """Moves primary domain groups through their life cycle and keeps a journal of what it did."""

    store: PrimaryDomainGroupStore
    validator: PrimaryDomainGroupValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryDomainGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain group {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDomainGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDomainGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_primary_domain_group_desk(
    store: PrimaryDomainGroupStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryDomainGroupDesk:
    return PrimaryDomainGroupDesk(
        store=store,
        validator=default_primary_domain_group_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_domain_group_engine(flags),
    )


def primary_domain_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_primary_domain_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_domain_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_primary_domain_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-domain-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
