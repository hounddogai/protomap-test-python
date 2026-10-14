"""Steward profiles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StewardProfileStatus(StrEnum):
    """Where a steward profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StewardProfile:
    """One steward profile, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    label: str
    channel: str
    name: str
    amount: float
    sample_rate: float
    cost: float
    status: StewardProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StewardProfileStatus) -> bool:
        match self.status:
            case StewardProfileStatus.NEW:
                match next_:
                    case StewardProfileStatus.QUEUED | StewardProfileStatus.RUNNING:
                        return True
                return False
            case StewardProfileStatus.QUEUED:
                return next_ == StewardProfileStatus.DONE or next_ == StewardProfileStatus.FAILED
            case StewardProfileStatus.RUNNING:
                match next_:
                    case StewardProfileStatus.DONE:
                        return True
                return False
            case StewardProfileStatus.DONE:
                return next_ == StewardProfileStatus.FAILED
        return False

    def move_to(self, next_: StewardProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.cost - self.amount, 2)

    def copy(self) -> StewardProfile:
        return StewardProfile(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            label=self.label,
            channel=self.channel,
            name=self.name,
            amount=self.amount,
            sample_rate=self.sample_rate,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_profile(code: str, title: str) -> StewardProfile:
    """Starts a steward profile in status new."""
    return StewardProfile(
        code=code,
        title=title,
        model_id="",
        label="",
        channel="",
        name="",
        amount=0.0,
        sample_rate=0.0,
        cost=0.0,
        status=StewardProfileStatus.NEW,
    )


class StewardProfileRule(Protocol):
    """A rule a steward profile must pass. Check returns its problems, or none."""

    def check(self, item: StewardProfile) -> list[str]: ...


@dataclass
class StewardProfileTitleLengthRule:
    max_length: int

    def check(self, item: StewardProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardProfileCostRangeRule:
    min: float
    max: float

    def check(self, item: StewardProfile) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class StewardProfileLabelLengthRule:
    max_length: int

    def check(self, item: StewardProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardProfileValidator:
    """Runs every rule of a steward profile."""

    rules: list[StewardProfileRule]

    def validate(self, item: StewardProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_profile_validator() -> StewardProfileValidator:
    return StewardProfileValidator(
        rules=[StewardProfileTitleLengthRule(max_length=255), StewardProfileCostRangeRule(min=7.3, max=3642.4), StewardProfileLabelLengthRule(max_length=80)],
    )


class StewardProfileStore(Protocol):
    """Keeps steward profiles by code."""

    def find(self, code: str) -> StewardProfile | None: ...

    def save(self, item: StewardProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardProfile]: ...


@dataclass
class MemoryStewardProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardProfile]
    order: list[str]

    def find(self, code: str) -> StewardProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardProfile) -> None:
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

    def list(self) -> list[StewardProfile]:
        out: list[StewardProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_profile_store() -> StewardProfileStore:
    return MemoryStewardProfileStore(items={}, order=[])


@dataclass
class CachedStewardProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardProfileStore
    entries: dict[str, StewardProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardProfile]:
        return self.inner.list()


def new_cached_steward_profile_store(
    inner: MemoryStewardProfileStore,
    ttl: int,
    clock: Clock,
) -> StewardProfileStore:
    return CachedStewardProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardProfileQuery:
    """Selects steward profiles. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardProfile) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardProfile]) -> list[StewardProfile]:
        matched: list[StewardProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_profiles(store: StewardProfileStore, query: StewardProfileQuery) -> list[StewardProfile]:
    return query.apply(store.list())


class StewardProfileStep(Protocol):
    """One step of the steward profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardProfile, value: float) -> float: ...


@dataclass
class RoundingStewardProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStewardProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStewardProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardProfileEngine:
    """Runs the steward profile steps in order and keeps a trace of each."""

    steps: list[StewardProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardProfile) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_profile_engine(flags: Registry) -> StewardProfileEngine:
    return StewardProfileEngine(
        steps=[RoundingStewardProfileAdjuster(step=0.25), PercentStewardProfileAdjuster(percent=17.1), FlaggedStewardProfileAdjuster(flags=flags, flag="steward-profile-rolling", percent=1.2)],
        trace=[],
        floor=3.0,
        ceiling=25851.7,
    )


@dataclass
class StewardProfileView:
    """How screens and exports show a steward profile."""

    code: str
    title: str
    model_id: str
    label: str
    channel: str
    name_text: str
    amount_text: str
    sample_rate: str
    cost_text: str
    status_label: str


def to_steward_profile_view(item: StewardProfile) -> StewardProfileView:
    return StewardProfileView(
        code=item.code,
        title=item.title,
        model_id=item.model_id,
        label=item.label,
        channel=truncate(item.channel, 120),
        name_text=truncate(item.name, 64),
        amount_text=format(item.amount, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_profile_views(items: list[StewardProfile]) -> list[StewardProfileView]:
    views: list[StewardProfileView] = []
    for item in items:
        views.append(to_steward_profile_view(item))
    return views


def sum_steward_profile_view(view: StewardProfileView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_cost = float(view.cost_text)
    return parsed_amount + parsed_sample_rate + parsed_cost


@dataclass
class StewardProfileWorkflow:
    """Moves steward profiles through their life cycle and keeps a journal of what it did."""

    store: StewardProfileStore
    validator: StewardProfileValidator
    clock: Clock
    journal: list[str]
    engine: StewardProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward profile {code} not found")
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


def new_steward_profile_workflow(
    store: StewardProfileStore,
    clock: Clock,
    flags: Registry,
) -> StewardProfileWorkflow:
    return StewardProfileWorkflow(
        store=store,
        validator=default_steward_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_profile_engine(flags),
    )


def classify_steward_profile(score: float) -> str:
    """Names the band a steward profile score falls in."""
    if score < 57.7:
        return "critical"
    if score < 95.6:
        return "ok"
    return "minimal"


def merge_steward_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
