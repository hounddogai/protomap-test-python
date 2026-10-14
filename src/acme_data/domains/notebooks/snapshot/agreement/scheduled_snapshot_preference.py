"""Scheduled snapshot preferences: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledSnapshotPreferenceStatus(StrEnum):
    """Where a scheduled snapshot preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledSnapshotPreference:
    """The record of a scheduled snapshot preference and its current status."""

    code: str
    name: str
    label: str
    retries: int
    drift: float
    cost: float
    archived: bool
    job_id: str
    priority: int
    owner_team: str
    status: ScheduledSnapshotPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotPreferenceStatus) -> bool:
        match self.status:
            case ScheduledSnapshotPreferenceStatus.DRAFT:
                return next_ == ScheduledSnapshotPreferenceStatus.ACTIVE or next_ == ScheduledSnapshotPreferenceStatus.CLOSED
            case ScheduledSnapshotPreferenceStatus.PENDING:
                match next_:
                    case ScheduledSnapshotPreferenceStatus.CLOSED:
                        return True
                return False
            case ScheduledSnapshotPreferenceStatus.ACTIVE:
                match next_:
                    case ScheduledSnapshotPreferenceStatus.CLOSED:
                        return True
                return False
            case ScheduledSnapshotPreferenceStatus.SUSPENDED:
                return next_ == ScheduledSnapshotPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledSnapshotPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled snapshot preference'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.drift - float(self.priority), 2)

    def copy(self) -> ScheduledSnapshotPreference:
        return ScheduledSnapshotPreference(
            code=self.code,
            name=self.name,
            label=self.label,
            retries=self.retries,
            drift=self.drift,
            cost=self.cost,
            archived=self.archived,
            job_id=self.job_id,
            priority=self.priority,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_snapshot_preference(code: str, name: str) -> ScheduledSnapshotPreference:
    """Starts a scheduled snapshot preference in status draft."""
    return ScheduledSnapshotPreference(
        code=code,
        name=name,
        label="",
        retries=0,
        drift=0.0,
        cost=0.0,
        archived=False,
        job_id="",
        priority=0,
        owner_team="",
        status=ScheduledSnapshotPreferenceStatus.DRAFT,
    )


class ScheduledSnapshotPreferenceRule(Protocol):
    """A rule a scheduled snapshot preference must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotPreference) -> list[str]: ...


@dataclass
class ScheduledSnapshotPreferenceCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSnapshotPreference) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSnapshotPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotPreferenceJobIdLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotPreference) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledSnapshotPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledSnapshotPreferenceAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledSnapshotPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class ScheduledSnapshotPreferenceArchivedGuardRule:
    limit: int

    def check(self, item: ScheduledSnapshotPreference) -> list[str]:
        if item.archived and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledSnapshotPreferenceValidator:
    """Runs every rule of a scheduled snapshot preference."""

    rules: list[ScheduledSnapshotPreferenceRule]

    def validate(self, item: ScheduledSnapshotPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSnapshotPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_preference_validator() -> ScheduledSnapshotPreferenceValidator:
    return ScheduledSnapshotPreferenceValidator(
        rules=[ScheduledSnapshotPreferenceCostRangeRule(min=3.1, max=382.3), ScheduledSnapshotPreferenceLabelLengthRule(max_length=3600), ScheduledSnapshotPreferenceJobIdLengthRule(max_length=64), ScheduledSnapshotPreferenceCodePrefixRule(prefix="X"), ScheduledSnapshotPreferenceAllowedNameRule(allowed=["legacy", "adaptive"]), ScheduledSnapshotPreferenceArchivedGuardRule(limit=64)],
    )


class ScheduledSnapshotPreferenceStore(Protocol):
    """Keeps scheduled snapshot preferences by code."""

    def find(self, code: str) -> ScheduledSnapshotPreference | None: ...

    def save(self, item: ScheduledSnapshotPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotPreference]: ...


@dataclass
class MemoryScheduledSnapshotPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotPreference]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotPreference) -> None:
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

    def list(self) -> list[ScheduledSnapshotPreference]:
        out: list[ScheduledSnapshotPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_preference_store() -> ScheduledSnapshotPreferenceStore:
    return MemoryScheduledSnapshotPreferenceStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotPreferenceStore
    entries: dict[str, ScheduledSnapshotPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotPreference]:
        return self.inner.list()


def new_cached_scheduled_snapshot_preference_store(
    inner: MemoryScheduledSnapshotPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotPreferenceStore:
    return CachedScheduledSnapshotPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotPreferenceQuery:
    """Selects scheduled snapshot preferences. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotPreference]) -> list[ScheduledSnapshotPreference]:
        matched: list[ScheduledSnapshotPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_preferences(
    store: ScheduledSnapshotPreferenceStore,
    query: ScheduledSnapshotPreferenceQuery,
) -> list[ScheduledSnapshotPreference]:
    return query.apply(store.list())


class ScheduledSnapshotPreferenceAdjuster(Protocol):
    """One step of the scheduled snapshot preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSnapshotPreference, value: float) -> float: ...


@dataclass
class MinimumScheduledSnapshotPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSnapshotPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledSnapshotPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSnapshotPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledSnapshotPreferenceCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: ScheduledSnapshotPreference, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class ScheduledSnapshotPreferenceEngine:
    """Runs the scheduled snapshot preference steps in order and keeps a trace of each."""

    steps: list[ScheduledSnapshotPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledSnapshotPreference) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledSnapshotPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_snapshot_preference_engine() -> ScheduledSnapshotPreferenceEngine:
    return ScheduledSnapshotPreferenceEngine(
        steps=[MinimumScheduledSnapshotPreferenceAdjuster(minimum=1.3), TieredScheduledSnapshotPreferenceAdjuster(bounds=[6049.0, 8247.0], rates=[1.12, 1.03]), ScheduledSnapshotPreferenceCostOffsetAdjuster(weight=1.24)],
        trace=[],
        floor=4.0,
        ceiling=53534.7,
    )


@dataclass
class ScheduledSnapshotPreferenceView:
    """How screens and exports show a scheduled snapshot preference."""

    code: str
    name: str
    label: str
    retries_text: str
    drift: str
    cost_text: str
    archived_text: str
    job_id: str
    priority: str
    owner_team_text: str
    status_label: str


def to_scheduled_snapshot_preference_view(item: ScheduledSnapshotPreference) -> ScheduledSnapshotPreferenceView:
    return ScheduledSnapshotPreferenceView(
        code=item.code,
        name=truncate(item.name, 120),
        label=truncate(item.label, 40),
        retries_text=str(item.retries),
        drift=format(item.drift, ".2f"),
        cost_text=format(item.cost, ".2f"),
        archived_text=f"{item.archived}",
        job_id=item.job_id,
        priority=str(item.priority),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_snapshot_preference_views(
    items: list[ScheduledSnapshotPreference],
) -> list[ScheduledSnapshotPreferenceView]:
    views: list[ScheduledSnapshotPreferenceView] = []
    for item in items:
        views.append(to_scheduled_snapshot_preference_view(item))
    return views


def sum_scheduled_snapshot_preference_view(view: ScheduledSnapshotPreferenceView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_drift = float(view.drift)
    parsed_cost = float(view.cost_text)
    return float(parsed_retries) + parsed_drift + parsed_cost


@dataclass
class ScheduledSnapshotPreferenceReport:
    """Totals of scheduled snapshot preferences by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_scheduled_snapshot_preference_report(
    title: str,
    items: list[ScheduledSnapshotPreference],
    clock: Clock,
) -> ScheduledSnapshotPreferenceReport:
    groups: dict[str, list[ScheduledSnapshotPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledSnapshotPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ScheduledSnapshotPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_snapshot_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-snapshot-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_snapshot_preference(score: float) -> str:
    """Names the band a scheduled snapshot preference score falls in."""
    if score < 3.6:
        return "medium"
    if score < 71.0:
        return "watch"
    if score < 79.6:
        return "ok"
    if score < 97.7:
        return "elevated"
    return "high"


def scheduled_snapshot_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2183.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2183.0:
            break
        spent += amount
        accepted += 1
    return accepted
