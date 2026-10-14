"""Connector profiles: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.cycle.connector_checkpoint import normalize_connector_checkpoint_code
from acme_data.domains.ingestion.connector.cycle.connector_cycle import ConnectorCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorProfileStatus(StrEnum):
    """Where a connector profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorProfile:
    """One connector profile, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    column: str
    budget: float
    batch_size: int
    watermark: int
    status: ConnectorProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorProfileStatus) -> bool:
        match self.status:
            case ConnectorProfileStatus.NEW:
                return next_ == ConnectorProfileStatus.QUEUED or next_ == ConnectorProfileStatus.FAILED
            case ConnectorProfileStatus.QUEUED:
                return next_ == ConnectorProfileStatus.DONE
            case ConnectorProfileStatus.RUNNING:
                return next_ == ConnectorProfileStatus.FAILED
            case ConnectorProfileStatus.DONE:
                match next_:
                    case ConnectorProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.budget * float(self.batch_size), 2)

    def copy(self) -> ConnectorProfile:
        return ConnectorProfile(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            column=self.column,
            budget=self.budget,
            batch_size=self.batch_size,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_profile(code: str, title: str) -> ConnectorProfile:
    """Starts a connector profile in status new."""
    return ConnectorProfile(
        code=code,
        title=title,
        checksum="",
        column="",
        budget=0.0,
        batch_size=0,
        watermark=0,
        status=ConnectorProfileStatus.NEW,
    )


class ConnectorProfileRule(Protocol):
    """A rule a connector profile must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorProfile) -> list[str]: ...


@dataclass
class ConnectorProfileChecksumLengthRule:
    max_length: int

    def check(self, item: ConnectorProfile) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorProfileBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorProfile) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ConnectorProfileAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ConnectorProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is inconsistent"]
        return []


@dataclass
class ConnectorProfileValidator:
    """Runs every rule of a connector profile."""

    rules: list[ConnectorProfileRule]

    def validate(self, item: ConnectorProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_profile_validator() -> ConnectorProfileValidator:
    return ConnectorProfileValidator(
        rules=[ConnectorProfileChecksumLengthRule(max_length=64), ConnectorProfileBatchSizeRangeRule(min=16, max=64), ConnectorProfileAllowedColumnRule(allowed=["primary"])],
    )


class ConnectorProfileStore(Protocol):
    """Keeps connector profiles by code."""

    def find(self, code: str) -> ConnectorProfile | None: ...

    def save(self, item: ConnectorProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorProfile]: ...


@dataclass
class MemoryConnectorProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorProfile]
    order: list[str]

    def find(self, code: str) -> ConnectorProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorProfile) -> None:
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

    def list(self) -> list[ConnectorProfile]:
        out: list[ConnectorProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_profile_store() -> ConnectorProfileStore:
    return MemoryConnectorProfileStore(items={}, order=[])


@dataclass
class CachedConnectorProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorProfileStore
    entries: dict[str, ConnectorProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorProfile]:
        return self.inner.list()


def new_cached_connector_profile_store(
    inner: MemoryConnectorProfileStore,
    ttl: int,
    clock: Clock,
) -> ConnectorProfileStore:
    return CachedConnectorProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorProfileQuery:
    """Selects connector profiles. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorProfile]) -> list[ConnectorProfile]:
        matched: list[ConnectorProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_profiles(store: ConnectorProfileStore, query: ConnectorProfileQuery) -> list[ConnectorProfile]:
    return query.apply(store.list())


class ConnectorProfileStep(Protocol):
    """One step of the connector profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorProfile, value: float) -> float: ...


@dataclass
class FlaggedConnectorProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorProfileBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ConnectorProfile, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class TitleConnectorProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConnectorProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConnectorProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConnectorProfileEngine:
    """Runs the connector profile steps in order and keeps a trace of each."""

    steps: list[ConnectorProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorProfile) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ConnectorProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_profile_engine(flags: Registry) -> ConnectorProfileEngine:
    return ConnectorProfileEngine(
        steps=[FlaggedConnectorProfileAdjuster(flags=flags, flag="connector-profile-legacy", percent=-8.9), MinimumConnectorProfileAdjuster(minimum=15.1), ConnectorProfileBudgetOffsetAdjuster(weight=1.81), TitleConnectorProfileAdjuster(factors={"east": 1.19, "south": 0.86}), CapConnectorProfileAdjuster(cap=25764.0)],
        trace=[],
        floor=4.8,
        ceiling=63800.3,
    )


@dataclass
class ConnectorProfileView:
    """How screens and exports show a connector profile."""

    code: str
    title_text: str
    checksum: str
    column_text: str
    budget_text: str
    batch_size: str
    watermark: str
    status_label: str


def to_connector_profile_view(item: ConnectorProfile) -> ConnectorProfileView:
    return ConnectorProfileView(
        code=item.code,
        title_text=item.title,
        checksum=item.checksum,
        column_text=item.column,
        budget_text=format(item.budget, ".2f"),
        batch_size=str(item.batch_size),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_connector_profile_views(items: list[ConnectorProfile]) -> list[ConnectorProfileView]:
    views: list[ConnectorProfileView] = []
    for item in items:
        views.append(to_connector_profile_view(item))
    return views


def sum_connector_profile_view(view: ConnectorProfileView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_batch_size = int(view.batch_size)
    parsed_watermark = int(view.watermark)
    return parsed_budget + float(parsed_batch_size) + float(parsed_watermark)


@dataclass
class ConnectorProfileReport:
    """Totals of connector profiles by title."""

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


def build_connector_profile_report(
    title: str,
    items: list[ConnectorProfile],
    clock: Clock,
) -> ConnectorProfileReport:
    groups: dict[str, list[ConnectorProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ConnectorProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_connector_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_connector_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_connector_cycles_for_profile(items: list[ConnectorCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_connector_profiles_from_cycle(items: list[ConnectorCycle]) -> list[ConnectorProfile]:
    out: list[ConnectorProfile] = []
    for item in items:
        derived = new_connector_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_connector_profile(item: ConnectorProfile) -> str:
    return normalize_connector_checkpoint_code(item.code)
