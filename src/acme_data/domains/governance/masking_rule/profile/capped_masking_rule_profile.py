"""Capped masking rule profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedMaskingRuleProfileStatus(StrEnum):
    """Where a capped masking rule profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedMaskingRuleProfile:
    """A capped masking rule profile. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    region: str
    cost: float
    attempts: int
    locale: str
    drift: float
    status: CappedMaskingRuleProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMaskingRuleProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedMaskingRuleProfileStatus) -> bool:
        match self.status:
            case CappedMaskingRuleProfileStatus.OPEN:
                match next_:
                    case CappedMaskingRuleProfileStatus.REOPENED:
                        return True
                return False
            case CappedMaskingRuleProfileStatus.IN_REVIEW:
                return next_ == CappedMaskingRuleProfileStatus.RESOLVED or next_ == CappedMaskingRuleProfileStatus.ARCHIVED
            case CappedMaskingRuleProfileStatus.RESOLVED:
                return next_ == CappedMaskingRuleProfileStatus.REOPENED
            case CappedMaskingRuleProfileStatus.REOPENED:
                match next_:
                    case CappedMaskingRuleProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedMaskingRuleProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped masking rule profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped masking rule profile'} {self.code}"

    def projected_load(self) -> float:
        return round(self.cost + float(self.capacity), 2)

    def copy(self) -> CappedMaskingRuleProfile:
        return CappedMaskingRuleProfile(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            region=self.region,
            cost=self.cost,
            attempts=self.attempts,
            locale=self.locale,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_masking_rule_profile(code: str, title: str) -> CappedMaskingRuleProfile:
    """Starts a capped masking rule profile in status open."""
    return CappedMaskingRuleProfile(
        code=code,
        title=title,
        capacity=0,
        region="",
        cost=0.0,
        attempts=0,
        locale="",
        drift=0.0,
        status=CappedMaskingRuleProfileStatus.OPEN,
    )


class CappedMaskingRuleProfileRule(Protocol):
    """A rule a capped masking rule profile must pass. Check returns its problems, or none."""

    def check(self, item: CappedMaskingRuleProfile) -> list[str]: ...


@dataclass
class CappedMaskingRuleProfileRequiredRegionRule:
    message: str

    def check(self, item: CappedMaskingRuleProfile) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMaskingRuleProfileTitleLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleProfileAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CappedMaskingRuleProfile) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class CappedMaskingRuleProfileCodeLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleProfileValidator:
    """Runs every rule of a capped masking rule profile."""

    rules: list[CappedMaskingRuleProfileRule]

    def validate(self, item: CappedMaskingRuleProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedMaskingRuleProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMaskingRuleProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_masking_rule_profile_validator() -> CappedMaskingRuleProfileValidator:
    return CappedMaskingRuleProfileValidator(
        rules=[CappedMaskingRuleProfileRequiredRegionRule(message="capped masking rule profile needs a value"), CappedMaskingRuleProfileTitleLengthRule(max_length=16), CappedMaskingRuleProfileAttemptsRangeRule(min=3600, max=86400), CappedMaskingRuleProfileCodeLengthRule(max_length=16)],
    )


class CappedMaskingRuleProfileStore(Protocol):
    """Keeps capped masking rule profiles by code."""

    def find(self, code: str) -> CappedMaskingRuleProfile | None: ...

    def save(self, item: CappedMaskingRuleProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMaskingRuleProfile]: ...


@dataclass
class MemoryCappedMaskingRuleProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMaskingRuleProfile]
    order: list[str]

    def find(self, code: str) -> CappedMaskingRuleProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMaskingRuleProfile) -> None:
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

    def list(self) -> list[CappedMaskingRuleProfile]:
        out: list[CappedMaskingRuleProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_masking_rule_profile_store() -> CappedMaskingRuleProfileStore:
    return MemoryCappedMaskingRuleProfileStore(items={}, order=[])


@dataclass
class CachedCappedMaskingRuleProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMaskingRuleProfileStore
    entries: dict[str, CappedMaskingRuleProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMaskingRuleProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMaskingRuleProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMaskingRuleProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMaskingRuleProfile]:
        return self.inner.list()


def new_cached_capped_masking_rule_profile_store(
    inner: MemoryCappedMaskingRuleProfileStore,
    ttl: int,
    clock: Clock,
) -> CappedMaskingRuleProfileStore:
    return CachedCappedMaskingRuleProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMaskingRuleProfileQuery:
    """Selects capped masking rule profiles. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMaskingRuleProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMaskingRuleProfile]) -> list[CappedMaskingRuleProfile]:
        matched: list[CappedMaskingRuleProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_masking_rule_profiles(
    store: CappedMaskingRuleProfileStore,
    query: CappedMaskingRuleProfileQuery,
) -> list[CappedMaskingRuleProfile]:
    return query.apply(store.list())


class CappedMaskingRuleProfileAdjuster(Protocol):
    """One step of the capped masking rule profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMaskingRuleProfile, value: float) -> float: ...


@dataclass
class CapCappedMaskingRuleProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMaskingRuleProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionCappedMaskingRuleProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: CappedMaskingRuleProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedMaskingRuleProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedMaskingRuleProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedMaskingRuleProfileEngine:
    """Runs the capped masking rule profile steps in order and keeps a trace of each."""

    steps: list[CappedMaskingRuleProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedMaskingRuleProfile) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedMaskingRuleProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_masking_rule_profile_engine() -> CappedMaskingRuleProfileEngine:
    return CappedMaskingRuleProfileEngine(
        steps=[CapCappedMaskingRuleProfileAdjuster(cap=20348.0), RegionCappedMaskingRuleProfileAdjuster(factors={"north": 0.93}), RoundingCappedMaskingRuleProfileAdjuster(step=0.25)],
        trace=[],
        floor=1.7,
        ceiling=50102.3,
    )


@dataclass
class CappedMaskingRuleProfileView:
    """How screens and exports show a capped masking rule profile."""

    code: str
    title_text: str
    capacity: str
    region_text: str
    cost: str
    attempts: str
    locale: str
    drift: str
    status_label: str


def to_capped_masking_rule_profile_view(item: CappedMaskingRuleProfile) -> CappedMaskingRuleProfileView:
    return CappedMaskingRuleProfileView(
        code=item.code,
        title_text=truncate(item.title, 40),
        capacity=str(item.capacity),
        region_text=item.region,
        cost=format(item.cost, ".2f"),
        attempts=str(item.attempts),
        locale=item.locale,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_masking_rule_profile_views(
    items: list[CappedMaskingRuleProfile],
) -> list[CappedMaskingRuleProfileView]:
    views: list[CappedMaskingRuleProfileView] = []
    for item in items:
        views.append(to_capped_masking_rule_profile_view(item))
    return views


def sum_capped_masking_rule_profile_view(view: CappedMaskingRuleProfileView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_cost = float(view.cost)
    parsed_attempts = int(view.attempts)
    return float(parsed_capacity) + parsed_cost + float(parsed_attempts)


@dataclass
class CappedMaskingRuleProfileWorkflow:
    """Moves capped masking rule profiles through their life cycle and keeps a journal of what it did."""

    store: CappedMaskingRuleProfileStore
    validator: CappedMaskingRuleProfileValidator
    clock: Clock
    journal: list[str]
    engine: CappedMaskingRuleProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped masking rule profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedMaskingRuleProfileStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped masking rule profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedMaskingRuleProfileStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped masking rule profile {code} not found")
        result = self.engine.evaluate(item)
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


def new_capped_masking_rule_profile_workflow(
    store: CappedMaskingRuleProfileStore,
    clock: Clock,
) -> CappedMaskingRuleProfileWorkflow:
    return CappedMaskingRuleProfileWorkflow(
        store=store,
        validator=default_capped_masking_rule_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_masking_rule_profile_engine(),
    )


def capped_masking_rule_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_capped_masking_rule_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-masking-rule-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_masking_rule_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
