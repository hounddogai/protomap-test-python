"""Default domain groups: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDomainGroupStatus(StrEnum):
    """Where a default domain group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultDomainGroup:
    """A default domain group. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    drift: float
    accuracy: float
    status: DefaultDomainGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDomainGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultDomainGroupStatus) -> bool:
        match self.status:
            case DefaultDomainGroupStatus.OPEN:
                match next_:
                    case DefaultDomainGroupStatus.IN_REVIEW | DefaultDomainGroupStatus.RESOLVED:
                        return True
                return False
            case DefaultDomainGroupStatus.IN_REVIEW:
                return next_ == DefaultDomainGroupStatus.RESOLVED or next_ == DefaultDomainGroupStatus.REOPENED
            case DefaultDomainGroupStatus.RESOLVED:
                return next_ == DefaultDomainGroupStatus.REOPENED or next_ == DefaultDomainGroupStatus.ARCHIVED
            case DefaultDomainGroupStatus.REOPENED:
                match next_:
                    case DefaultDomainGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDomainGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default domain group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(self.drift * self.accuracy, 2)

    def copy(self) -> DefaultDomainGroup:
        return DefaultDomainGroup(
            code=self.code,
            name=self.name,
            version=self.version,
            drift=self.drift,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_domain_group(code: str, name: str) -> DefaultDomainGroup:
    """Starts a default domain group in status open."""
    return DefaultDomainGroup(
        code=code,
        name=name,
        version=0,
        drift=0.0,
        accuracy=0.0,
        status=DefaultDomainGroupStatus.OPEN,
    )


class DefaultDomainGroupRule(Protocol):
    """A rule a default domain group must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDomainGroup) -> list[str]: ...


@dataclass
class DefaultDomainGroupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDomainGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDomainGroupDriftRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDomainGroup) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class DefaultDomainGroupNameLengthRule:
    max_length: int

    def check(self, item: DefaultDomainGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDomainGroupCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDomainGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDomainGroupValidator:
    """Runs every rule of a default domain group."""

    rules: list[DefaultDomainGroupRule]

    def validate(self, item: DefaultDomainGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDomainGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDomainGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_domain_group_validator() -> DefaultDomainGroupValidator:
    return DefaultDomainGroupValidator(
        rules=[DefaultDomainGroupCodeLengthRule(max_length=3600), DefaultDomainGroupDriftRangeRule(min=0.5, max=1786.1), DefaultDomainGroupNameLengthRule(max_length=255), DefaultDomainGroupCodePrefixRule(prefix="OPS")],
    )


class DefaultDomainGroupStore(Protocol):
    """Keeps default domain groups by code."""

    def find(self, code: str) -> DefaultDomainGroup | None: ...

    def save(self, item: DefaultDomainGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDomainGroup]: ...


@dataclass
class MemoryDefaultDomainGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDomainGroup]
    order: list[str]

    def find(self, code: str) -> DefaultDomainGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDomainGroup) -> None:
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

    def list(self) -> list[DefaultDomainGroup]:
        out: list[DefaultDomainGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_domain_group_store() -> DefaultDomainGroupStore:
    return MemoryDefaultDomainGroupStore(items={}, order=[])


@dataclass
class CachedDefaultDomainGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDomainGroupStore
    entries: dict[str, DefaultDomainGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDomainGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDomainGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDomainGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDomainGroup]:
        return self.inner.list()


def new_cached_default_domain_group_store(
    inner: MemoryDefaultDomainGroupStore,
    ttl: int,
    clock: Clock,
) -> DefaultDomainGroupStore:
    return CachedDefaultDomainGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDomainGroupQuery:
    """Selects default domain groups. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDomainGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDomainGroup]) -> list[DefaultDomainGroup]:
        matched: list[DefaultDomainGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_domain_groups(
    store: DefaultDomainGroupStore,
    query: DefaultDomainGroupQuery,
) -> list[DefaultDomainGroup]:
    return query.apply(store.list())


class DefaultDomainGroupFactor(Protocol):
    """One step of the default domain group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDomainGroup, value: float) -> float: ...


@dataclass
class DefaultDomainGroupDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: DefaultDomainGroup, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentDefaultDomainGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDomainGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultDomainGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDomainGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultDomainGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDomainGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultDomainGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultDomainGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultDomainGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDomainGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultDomainGroupEngine:
    """Runs the default domain group steps in order and keeps a trace of each."""

    steps: list[DefaultDomainGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultDomainGroup) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[DefaultDomainGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_domain_group_engine(flags: Registry) -> DefaultDomainGroupEngine:
    return DefaultDomainGroupEngine(
        steps=[DefaultDomainGroupDriftOffsetAdjuster(weight=0.27), PercentDefaultDomainGroupAdjuster(percent=24.8), TieredDefaultDomainGroupAdjuster(bounds=[206.0, 7666.0], rates=[0.95, 0.83]), MinimumDefaultDomainGroupAdjuster(minimum=27.9), FlaggedDefaultDomainGroupAdjuster(flags=flags, flag="default-domain-group-pending", percent=-5.9), RoundingDefaultDomainGroupAdjuster(step=0.25)],
        trace=[],
        floor=1.6,
        ceiling=21438.4,
    )


@dataclass
class DefaultDomainGroupReport:
    """Totals of default domain groups by name."""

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


def build_default_domain_group_report(
    title: str,
    items: list[DefaultDomainGroup],
    clock: Clock,
) -> DefaultDomainGroupReport:
    groups: dict[str, list[DefaultDomainGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultDomainGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return DefaultDomainGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultDomainGroupCoordinator:
    """Moves default domain groups through their life cycle and keeps a journal of what it did."""

    store: DefaultDomainGroupStore
    validator: DefaultDomainGroupValidator
    clock: Clock
    journal: list[str]
    engine: DefaultDomainGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default domain group {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDomainGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default domain group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDomainGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default domain group {code} not found")
        result = self.engine.price(item)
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


def new_default_domain_group_coordinator(
    store: DefaultDomainGroupStore,
    clock: Clock,
    flags: Registry,
) -> DefaultDomainGroupCoordinator:
    return DefaultDomainGroupCoordinator(
        store=store,
        validator=default_default_domain_group_validator(),
        clock=clock,
        journal=[],
        engine=default_default_domain_group_engine(flags),
    )


def merge_default_domain_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_domain_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25752.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25752.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_domain_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_default_domain_group(score: float) -> str:
    """Names the band a default domain group score falls in."""
    if score < 8.2:
        return "critical"
    if score < 27.5:
        return "watch"
    if score < 57.0:
        return "minimal"
    return "high"
