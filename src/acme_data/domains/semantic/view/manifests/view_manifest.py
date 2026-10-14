"""View manifests: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.schedule.measure_assignment import measure_assignment_bucket
from acme_data.domains.semantic.measure.schedule.measure_schedule import MeasureSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewManifestStatus(StrEnum):
    """Where a view manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ViewManifest:
    """The record of a view manifest and its current status."""

    code: str
    name: str
    tags: list[str]
    external_ref: str
    owner_id: str
    pinned: bool
    checksum: str
    updated_at: int
    status: ViewManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ViewManifestStatus) -> bool:
        match self.status:
            case ViewManifestStatus.DRAFT:
                return next_ == ViewManifestStatus.CLOSED
            case ViewManifestStatus.PENDING:
                match next_:
                    case ViewManifestStatus.ACTIVE | ViewManifestStatus.CLOSED:
                        return True
                return False
            case ViewManifestStatus.ACTIVE:
                return next_ == ViewManifestStatus.SUSPENDED or next_ == ViewManifestStatus.CLOSED
            case ViewManifestStatus.SUSPENDED:
                return next_ == ViewManifestStatus.CLOSED
        return False

    def move_to(self, next_: ViewManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> ViewManifest:
        return ViewManifest(
            code=self.code,
            name=self.name,
            tags=self.tags,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            pinned=self.pinned,
            checksum=self.checksum,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_manifest(code: str, name: str) -> ViewManifest:
    """Starts a view manifest in status draft."""
    return ViewManifest(
        code=code,
        name=name,
        tags=[],
        external_ref="",
        owner_id="",
        pinned=False,
        checksum="",
        updated_at=0,
        status=ViewManifestStatus.DRAFT,
    )


class ViewManifestRule(Protocol):
    """A rule a view manifest must pass. Check returns its problems, or none."""

    def check(self, item: ViewManifest) -> list[str]: ...


@dataclass
class ViewManifestRequiredOwnerIdRule:
    message: str

    def check(self, item: ViewManifest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewManifestCodePrefixRule:
    prefix: str

    def check(self, item: ViewManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewManifestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ViewManifest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ViewManifestRequiredCodeRule:
    message: str

    def check(self, item: ViewManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewManifestAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ViewManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is inconsistent"]
        return []


@dataclass
class ViewManifestValidator:
    """Runs every rule of a view manifest."""

    rules: list[ViewManifestRule]

    def validate(self, item: ViewManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_manifest_validator() -> ViewManifestValidator:
    return ViewManifestValidator(
        rules=[ViewManifestRequiredOwnerIdRule(message="view manifest needs this field"), ViewManifestCodePrefixRule(prefix="ACM"), ViewManifestTagsLimitRule(max_count=64, banned=["capped", "rolling"]), ViewManifestRequiredCodeRule(message="view manifest needs a value"), ViewManifestAllowedChecksumRule(allowed=[])],
    )


class ViewManifestStore(Protocol):
    """Keeps view manifests by code."""

    def find(self, code: str) -> ViewManifest | None: ...

    def save(self, item: ViewManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewManifest]: ...


@dataclass
class MemoryViewManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewManifest]
    order: list[str]

    def find(self, code: str) -> ViewManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewManifest) -> None:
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

    def list(self) -> list[ViewManifest]:
        out: list[ViewManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_manifest_store() -> ViewManifestStore:
    return MemoryViewManifestStore(items={}, order=[])


@dataclass
class CachedViewManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewManifestStore
    entries: dict[str, ViewManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewManifest]:
        return self.inner.list()


def new_cached_view_manifest_store(inner: MemoryViewManifestStore, ttl: int, clock: Clock) -> ViewManifestStore:
    return CachedViewManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewManifestQuery:
    """Selects view manifests. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewManifest]) -> list[ViewManifest]:
        matched: list[ViewManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_manifests(store: ViewManifestStore, query: ViewManifestQuery) -> list[ViewManifest]:
    return query.apply(store.list())


class ViewManifestAdjuster(Protocol):
    """One step of the view manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewManifest, value: float) -> float: ...


@dataclass
class CapViewManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedViewManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameViewManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ViewManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumViewManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ViewManifestUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ViewManifest, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredViewManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewManifestEngine:
    """Runs the view manifest steps in order and keeps a trace of each."""

    steps: list[ViewManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ViewManifest) -> float:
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

    def evaluate_all(self, items: list[ViewManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_view_manifest_engine(flags: Registry) -> ViewManifestEngine:
    return ViewManifestEngine(
        steps=[CapViewManifestAdjuster(cap=831.0), FlaggedViewManifestAdjuster(flags=flags, flag="view-manifest-pending", percent=2.0), NameViewManifestAdjuster(factors={"retail": 0.99, "online": 1.31}), MinimumViewManifestAdjuster(minimum=8.1), ViewManifestUpdatedAtOffsetAdjuster(weight=1.45), TieredViewManifestAdjuster(bounds=[6337.0, 8871.0], rates=[0.91, 1.17])],
        trace=[],
        floor=0.8,
        ceiling=16025.8,
    )


@dataclass
class ViewManifestReport:
    """Totals of view manifests by name."""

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


def build_view_manifest_report(title: str, items: list[ViewManifest], clock: Clock) -> ViewManifestReport:
    groups: dict[str, list[ViewManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88252.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88252.0:
            break
        spent += amount
        accepted += 1
    return accepted


def view_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_view_manifest(score: float) -> str:
    """Names the band a view manifest score falls in."""
    if score < 1.6:
        return "high"
    if score < 2.1:
        return "ok"
    if score < 41.7:
        return "minimal"
    if score < 45.1:
        return "medium"
    return "low"


def probe_view_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_measure_schedules_for_manifest(items: list[MeasureSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_view_manifests_from_schedule(items: list[MeasureSchedule]) -> list[ViewManifest]:
    out: list[ViewManifest] = []
    for item in items:
        derived = new_view_manifest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_view_manifest(item: ViewManifest) -> str:
    return measure_assignment_bucket(item.measured_value())
