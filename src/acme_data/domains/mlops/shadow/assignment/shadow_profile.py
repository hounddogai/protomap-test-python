"""Shadow profiles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowProfileStatus(StrEnum):
    """Where a shadow profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowProfile:
    """One shadow profile, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    category: str
    attributes: dict[str, str]
    status: ShadowProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowProfileStatus) -> bool:
        match self.status:
            case ShadowProfileStatus.PROPOSED:
                match next_:
                    case ShadowProfileStatus.APPROVED | ShadowProfileStatus.WITHDRAWN:
                        return True
                return False
            case ShadowProfileStatus.APPROVED:
                return next_ == ShadowProfileStatus.WITHDRAWN
            case ShadowProfileStatus.REJECTED:
                match next_:
                    case ShadowProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> ShadowProfile:
        return ShadowProfile(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            category=self.category,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_shadow_profile(code: str, title: str) -> ShadowProfile:
    """Starts a shadow profile in status proposed."""
    return ShadowProfile(
        code=code,
        title=title,
        bytes_scanned=0,
        category="",
        attributes={},
        status=ShadowProfileStatus.PROPOSED,
    )


class ShadowProfileRule(Protocol):
    """A rule a shadow profile must pass. Check returns its problems, or none."""

    def check(self, item: ShadowProfile) -> list[str]: ...


@dataclass
class ShadowProfileRequiredTitleRule:
    message: str

    def check(self, item: ShadowProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowProfileTitleLengthRule:
    max_length: int

    def check(self, item: ShadowProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowProfileBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ShadowProfile) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowProfileCodePrefixRule:
    prefix: str

    def check(self, item: ShadowProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowProfileCategoryLengthRule:
    max_length: int

    def check(self, item: ShadowProfile) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowProfileValidator:
    """Runs every rule of a shadow profile."""

    rules: list[ShadowProfileRule]

    def validate(self, item: ShadowProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_profile_validator() -> ShadowProfileValidator:
    return ShadowProfileValidator(
        rules=[ShadowProfileRequiredTitleRule(message="shadow profile needs an entry"), ShadowProfileTitleLengthRule(max_length=32), ShadowProfileBytesScannedRangeRule(min=64, max=120), ShadowProfileCodePrefixRule(prefix="OPS"), ShadowProfileCategoryLengthRule(max_length=1000)],
    )


class ShadowProfileStore(Protocol):
    """Keeps shadow profiles by code."""

    def find(self, code: str) -> ShadowProfile | None: ...

    def save(self, item: ShadowProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowProfile]: ...


@dataclass
class MemoryShadowProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowProfile]
    order: list[str]

    def find(self, code: str) -> ShadowProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowProfile) -> None:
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

    def list(self) -> list[ShadowProfile]:
        out: list[ShadowProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_profile_store() -> ShadowProfileStore:
    return MemoryShadowProfileStore(items={}, order=[])


@dataclass
class CachedShadowProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowProfileStore
    entries: dict[str, ShadowProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowProfile]:
        return self.inner.list()


def new_cached_shadow_profile_store(inner: MemoryShadowProfileStore, ttl: int, clock: Clock) -> ShadowProfileStore:
    return CachedShadowProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowProfileQuery:
    """Selects shadow profiles. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowProfile) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowProfile]) -> list[ShadowProfile]:
        matched: list[ShadowProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_profiles(store: ShadowProfileStore, query: ShadowProfileQuery) -> list[ShadowProfile]:
    return query.apply(store.list())


class ShadowProfileStep(Protocol):
    """One step of the shadow profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowProfile, value: float) -> float: ...


@dataclass
class PercentShadowProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumShadowProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredShadowProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ShadowProfileBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ShadowProfile, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class ShadowProfileEngine:
    """Runs the shadow profile steps in order and keeps a trace of each."""

    steps: list[ShadowProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ShadowProfile) -> float:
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

    def evaluate_all(self, items: list[ShadowProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_shadow_profile_engine() -> ShadowProfileEngine:
    return ShadowProfileEngine(
        steps=[PercentShadowProfileAdjuster(percent=8.8), MinimumShadowProfileAdjuster(minimum=6.1), TieredShadowProfileAdjuster(bounds=[2034.0, 6589.0], rates=[0.91, 1.18]), ShadowProfileBytesScannedOffsetAdjuster(weight=1.15)],
        trace=[],
        floor=2.2,
        ceiling=94945.1,
    )


@dataclass
class ShadowProfileView:
    """How screens and exports show a shadow profile."""

    code_text: str
    title: str
    bytes_scanned: str
    category: str
    status_label: str


def to_shadow_profile_view(item: ShadowProfile) -> ShadowProfileView:
    return ShadowProfileView(
        code_text=item.code,
        title=truncate(item.title, 80),
        bytes_scanned=str(item.bytes_scanned),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_profile_views(items: list[ShadowProfile]) -> list[ShadowProfileView]:
    views: list[ShadowProfileView] = []
    for item in items:
        views.append(to_shadow_profile_view(item))
    return views


def sum_shadow_profile_view(view: ShadowProfileView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class ShadowProfileWorkflow:
    """Moves shadow profiles through their life cycle and keeps a journal of what it did."""

    store: ShadowProfileStore
    validator: ShadowProfileValidator
    clock: Clock
    journal: list[str]
    engine: ShadowProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow profile {code} not found")
        result = self.engine.compute(item)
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


def new_shadow_profile_workflow(store: ShadowProfileStore, clock: Clock) -> ShadowProfileWorkflow:
    return ShadowProfileWorkflow(
        store=store,
        validator=default_shadow_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_profile_engine(),
    )


def merge_shadow_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_shadow_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_shadow_profile(score: float) -> str:
    """Names the band a shadow profile score falls in."""
    if score < 7.3:
        return "critical"
    if score < 34.5:
        return "minimal"
    if score < 48.9:
        return "medium"
    if score < 93.5:
        return "elevated"
    return "low"


def shadow_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
