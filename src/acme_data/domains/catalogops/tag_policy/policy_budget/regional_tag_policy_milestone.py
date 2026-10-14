"""Regional tag policy milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalTagPolicyMilestoneStatus(StrEnum):
    """Where a regional tag policy milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalTagPolicyMilestone:
    """The record of a regional tag policy milestone and its current status."""

    code: str
    title: str
    owner_id: str
    margin: float
    retries: int
    region: str
    attempts: int
    external_ref: str
    status: RegionalTagPolicyMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTagPolicyMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalTagPolicyMilestoneStatus) -> bool:
        match self.status:
            case RegionalTagPolicyMilestoneStatus.NEW:
                match next_:
                    case RegionalTagPolicyMilestoneStatus.QUEUED | RegionalTagPolicyMilestoneStatus.DONE:
                        return True
                return False
            case RegionalTagPolicyMilestoneStatus.QUEUED:
                return next_ == RegionalTagPolicyMilestoneStatus.FAILED
            case RegionalTagPolicyMilestoneStatus.RUNNING:
                return next_ == RegionalTagPolicyMilestoneStatus.DONE
            case RegionalTagPolicyMilestoneStatus.DONE:
                return next_ == RegionalTagPolicyMilestoneStatus.FAILED
        return False

    def move_to(self, next_: RegionalTagPolicyMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional tag policy milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) * self.margin, 2)

    def copy(self) -> RegionalTagPolicyMilestone:
        return RegionalTagPolicyMilestone(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            margin=self.margin,
            retries=self.retries,
            region=self.region,
            attempts=self.attempts,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_tag_policy_milestone(code: str, title: str) -> RegionalTagPolicyMilestone:
    """Starts a regional tag policy milestone in status new."""
    return RegionalTagPolicyMilestone(
        code=code,
        title=title,
        owner_id="",
        margin=0.0,
        retries=0,
        region="",
        attempts=0,
        external_ref="",
        status=RegionalTagPolicyMilestoneStatus.NEW,
    )


class RegionalTagPolicyMilestoneRule(Protocol):
    """A rule a regional tag policy milestone must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTagPolicyMilestone) -> list[str]: ...


@dataclass
class RegionalTagPolicyMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: RegionalTagPolicyMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTagPolicyMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalTagPolicyMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class RegionalTagPolicyMilestoneMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTagPolicyMilestone) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RegionalTagPolicyMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTagPolicyMilestone) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTagPolicyMilestoneValidator:
    """Runs every rule of a regional tag policy milestone."""

    rules: list[RegionalTagPolicyMilestoneRule]

    def validate(self, item: RegionalTagPolicyMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTagPolicyMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTagPolicyMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_tag_policy_milestone_validator() -> RegionalTagPolicyMilestoneValidator:
    return RegionalTagPolicyMilestoneValidator(
        rules=[RegionalTagPolicyMilestoneCodeLengthRule(max_length=3600), RegionalTagPolicyMilestoneAllowedCodeRule(allowed=["regional", "pending"]), RegionalTagPolicyMilestoneMarginRangeRule(min=6.2, max=3830.2), RegionalTagPolicyMilestoneRetriesRangeRule(min=32, max=64)],
    )


class RegionalTagPolicyMilestoneStore(Protocol):
    """Keeps regional tag policy milestones by code."""

    def find(self, code: str) -> RegionalTagPolicyMilestone | None: ...

    def save(self, item: RegionalTagPolicyMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTagPolicyMilestone]: ...


@dataclass
class MemoryRegionalTagPolicyMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTagPolicyMilestone]
    order: list[str]

    def find(self, code: str) -> RegionalTagPolicyMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTagPolicyMilestone) -> None:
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

    def list(self) -> list[RegionalTagPolicyMilestone]:
        out: list[RegionalTagPolicyMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_tag_policy_milestone_store() -> RegionalTagPolicyMilestoneStore:
    return MemoryRegionalTagPolicyMilestoneStore(items={}, order=[])


@dataclass
class CachedRegionalTagPolicyMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTagPolicyMilestoneStore
    entries: dict[str, RegionalTagPolicyMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTagPolicyMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTagPolicyMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTagPolicyMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTagPolicyMilestone]:
        return self.inner.list()


def new_cached_regional_tag_policy_milestone_store(
    inner: MemoryRegionalTagPolicyMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RegionalTagPolicyMilestoneStore:
    return CachedRegionalTagPolicyMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTagPolicyMilestoneQuery:
    """Selects regional tag policy milestones. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTagPolicyMilestone) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTagPolicyMilestone]) -> list[RegionalTagPolicyMilestone]:
        matched: list[RegionalTagPolicyMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_tag_policy_milestones(
    store: RegionalTagPolicyMilestoneStore,
    query: RegionalTagPolicyMilestoneQuery,
) -> list[RegionalTagPolicyMilestone]:
    return query.apply(store.list())


class RegionalTagPolicyMilestoneAdjuster(Protocol):
    """One step of the regional tag policy milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTagPolicyMilestone, value: float) -> float: ...


@dataclass
class FlaggedRegionalTagPolicyMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTagPolicyMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalTagPolicyMilestoneAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RegionalTagPolicyMilestone, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredRegionalTagPolicyMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalTagPolicyMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalTagPolicyMilestoneEngine:
    """Runs the regional tag policy milestone steps in order and keeps a trace of each."""

    steps: list[RegionalTagPolicyMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalTagPolicyMilestone) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTagPolicyMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_tag_policy_milestone_engine(flags: Registry) -> RegionalTagPolicyMilestoneEngine:
    return RegionalTagPolicyMilestoneEngine(
        steps=[FlaggedRegionalTagPolicyMilestoneAdjuster(flags=flags, flag="regional-tag-policy-milestone-strict", percent=3.5), RegionalTagPolicyMilestoneAttemptsOffsetAdjuster(weight=1.42), TieredRegionalTagPolicyMilestoneAdjuster(bounds=[8541.0, 9478.0], rates=[1.1, 0.9])],
        trace=[],
        floor=1.8,
        ceiling=48388.1,
    )


@dataclass
class RegionalTagPolicyMilestoneView:
    """How screens and exports show a regional tag policy milestone."""

    code: str
    title: str
    owner_id_text: str
    margin_text: str
    retries_text: str
    region: str
    attempts: str
    external_ref: str
    status_label: str


def to_regional_tag_policy_milestone_view(item: RegionalTagPolicyMilestone) -> RegionalTagPolicyMilestoneView:
    return RegionalTagPolicyMilestoneView(
        code=truncate(item.code, 120),
        title=item.title,
        owner_id_text=item.owner_id,
        margin_text=format(item.margin, ".2f"),
        retries_text=str(item.retries),
        region=truncate(item.region, 80),
        attempts=str(item.attempts),
        external_ref=truncate(item.external_ref, 64),
        status_label=f"{item.status}".upper(),
    )


def to_regional_tag_policy_milestone_views(
    items: list[RegionalTagPolicyMilestone],
) -> list[RegionalTagPolicyMilestoneView]:
    views: list[RegionalTagPolicyMilestoneView] = []
    for item in items:
        views.append(to_regional_tag_policy_milestone_view(item))
    return views


def sum_regional_tag_policy_milestone_view(view: RegionalTagPolicyMilestoneView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_retries = int(view.retries_text)
    parsed_attempts = int(view.attempts)
    return parsed_margin + float(parsed_retries) + float(parsed_attempts)


@dataclass
class RegionalTagPolicyMilestoneReport:
    """Totals of regional tag policy milestones by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_regional_tag_policy_milestone_report(
    title: str,
    items: list[RegionalTagPolicyMilestone],
    clock: Clock,
) -> RegionalTagPolicyMilestoneReport:
    groups: dict[str, list[RegionalTagPolicyMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalTagPolicyMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return RegionalTagPolicyMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalTagPolicyMilestoneDesk:
    """Moves regional tag policy milestones through their life cycle and keeps a journal of what it did."""

    store: RegionalTagPolicyMilestoneStore
    validator: RegionalTagPolicyMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: RegionalTagPolicyMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTagPolicyMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTagPolicyMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_tag_policy_milestone_desk(
    store: RegionalTagPolicyMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> RegionalTagPolicyMilestoneDesk:
    return RegionalTagPolicyMilestoneDesk(
        store=store,
        validator=default_regional_tag_policy_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_tag_policy_milestone_engine(flags),
    )


def regional_tag_policy_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_tag_policy_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
