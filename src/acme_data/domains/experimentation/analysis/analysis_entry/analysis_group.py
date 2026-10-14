"""Analysis groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AnalysisGroupStatus(StrEnum):
    """Where a analysis group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AnalysisGroup:
    """A analysis group. Its code is unique within a tenant."""

    code: str
    name: str
    tags: list[str]
    rate: float
    pinned: bool
    drift: float
    expires_at: int
    status: AnalysisGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AnalysisGroupStatus) -> bool:
        match self.status:
            case AnalysisGroupStatus.OPEN:
                return next_ == AnalysisGroupStatus.RESOLVED
            case AnalysisGroupStatus.IN_REVIEW:
                return next_ == AnalysisGroupStatus.REOPENED or next_ == AnalysisGroupStatus.ARCHIVED
            case AnalysisGroupStatus.RESOLVED:
                match next_:
                    case AnalysisGroupStatus.REOPENED:
                        return True
                return False
            case AnalysisGroupStatus.REOPENED:
                return next_ == AnalysisGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: AnalysisGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'analysis group'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.drift - float(self.expires_at), 2)

    def copy(self) -> AnalysisGroup:
        return AnalysisGroup(
            code=self.code,
            name=self.name,
            tags=self.tags,
            rate=self.rate,
            pinned=self.pinned,
            drift=self.drift,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_group(code: str, name: str) -> AnalysisGroup:
    """Starts a analysis group in status open."""
    return AnalysisGroup(
        code=code,
        name=name,
        tags=[],
        rate=0.0,
        pinned=False,
        drift=0.0,
        expires_at=0,
        status=AnalysisGroupStatus.OPEN,
    )


class AnalysisGroupRule(Protocol):
    """A rule a analysis group must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisGroup) -> list[str]: ...


@dataclass
class AnalysisGroupRateRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisGroup) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisGroupRequiredNameRule:
    message: str

    def check(self, item: AnalysisGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisGroupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AnalysisGroup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AnalysisGroupRequiredCodeRule:
    message: str

    def check(self, item: AnalysisGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisGroupCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisGroupCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisGroupValidator:
    """Runs every rule of a analysis group."""

    rules: list[AnalysisGroupRule]

    def validate(self, item: AnalysisGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_group_validator() -> AnalysisGroupValidator:
    return AnalysisGroupValidator(
        rules=[AnalysisGroupRateRangeRule(min=7.7, max=3598.1), AnalysisGroupRequiredNameRule(message="analysis group needs an entry"), AnalysisGroupTagsLimitRule(max_count=64, banned=[]), AnalysisGroupRequiredCodeRule(message="analysis group needs a value"), AnalysisGroupCodeLengthRule(max_length=80), AnalysisGroupCodePrefixRule(prefix="X")],
    )


class AnalysisGroupStore(Protocol):
    """Keeps analysis groups by code."""

    def find(self, code: str) -> AnalysisGroup | None: ...

    def save(self, item: AnalysisGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisGroup]: ...


@dataclass
class MemoryAnalysisGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisGroup]
    order: list[str]

    def find(self, code: str) -> AnalysisGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisGroup) -> None:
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

    def list(self) -> list[AnalysisGroup]:
        out: list[AnalysisGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_group_store() -> AnalysisGroupStore:
    return MemoryAnalysisGroupStore(items={}, order=[])


@dataclass
class CachedAnalysisGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisGroupStore
    entries: dict[str, AnalysisGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisGroup]:
        return self.inner.list()


def new_cached_analysis_group_store(inner: MemoryAnalysisGroupStore, ttl: int, clock: Clock) -> AnalysisGroupStore:
    return CachedAnalysisGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisGroupQuery:
    """Selects analysis groups. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisGroup]) -> list[AnalysisGroup]:
        matched: list[AnalysisGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_groups(store: AnalysisGroupStore, query: AnalysisGroupQuery) -> list[AnalysisGroup]:
    return query.apply(store.list())


class AnalysisGroupStep(Protocol):
    """One step of the analysis group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisGroup, value: float) -> float: ...


@dataclass
class RoundingAnalysisGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAnalysisGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAnalysisGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AnalysisGroupEngine:
    """Runs the analysis group steps in order and keeps a trace of each."""

    steps: list[AnalysisGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisGroup) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_group_engine(flags: Registry) -> AnalysisGroupEngine:
    return AnalysisGroupEngine(
        steps=[RoundingAnalysisGroupAdjuster(step=0.25), TieredAnalysisGroupAdjuster(bounds=[678.0, 2664.0, 4619.0], rates=[0.95, 1.01, 0.89]), FlaggedAnalysisGroupAdjuster(flags=flags, flag="analysis-group-manual", percent=-9.0), MinimumAnalysisGroupAdjuster(minimum=46.1)],
        trace=[],
        floor=1.6,
        ceiling=63850.1,
    )


@dataclass
class AnalysisGroupView:
    """How screens and exports show a analysis group."""

    code: str
    name_text: str
    rate: str
    pinned: str
    drift_text: str
    expires_at: str
    status_label: str


def to_analysis_group_view(item: AnalysisGroup) -> AnalysisGroupView:
    return AnalysisGroupView(
        code=item.code,
        name_text=truncate(item.name, 40),
        rate=format(item.rate, ".2f"),
        pinned=f"{item.pinned}",
        drift_text=format(item.drift, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_group_views(items: list[AnalysisGroup]) -> list[AnalysisGroupView]:
    views: list[AnalysisGroupView] = []
    for item in items:
        views.append(to_analysis_group_view(item))
    return views


def sum_analysis_group_view(view: AnalysisGroupView) -> float:
    parsed_rate = float(view.rate)
    parsed_drift = float(view.drift_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_rate + parsed_drift + float(parsed_expires_at)


@dataclass
class AnalysisGroupService:
    """Moves analysis groups through their life cycle and keeps a journal of what it did."""

    store: AnalysisGroupStore
    validator: AnalysisGroupValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis group {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_analysis_group_service(store: AnalysisGroupStore, clock: Clock, flags: Registry) -> AnalysisGroupService:
    return AnalysisGroupService(
        store=store,
        validator=default_analysis_group_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_group_engine(flags),
    )


def analysis_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
