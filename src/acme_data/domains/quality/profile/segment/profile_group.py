"""Profile groups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ProfileGroupStatus(StrEnum):
    """Where a profile group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileGroup:
    """One profile group, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    category: str
    checksum: str
    retries: int
    active: bool
    priority: int
    segment: str
    status: ProfileGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileGroupStatus) -> bool:
        match self.status:
            case ProfileGroupStatus.NEW:
                return next_ == ProfileGroupStatus.RUNNING or next_ == ProfileGroupStatus.DONE
            case ProfileGroupStatus.QUEUED:
                match next_:
                    case ProfileGroupStatus.DONE | ProfileGroupStatus.FAILED:
                        return True
                return False
            case ProfileGroupStatus.RUNNING:
                return next_ == ProfileGroupStatus.DONE
            case ProfileGroupStatus.DONE:
                match next_:
                    case ProfileGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'profile group'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.priority) - float(self.retries), 2)

    def copy(self) -> ProfileGroup:
        return ProfileGroup(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            category=self.category,
            checksum=self.checksum,
            retries=self.retries,
            active=self.active,
            priority=self.priority,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_profile_group(code: str, title: str) -> ProfileGroup:
    """Starts a profile group in status new."""
    return ProfileGroup(
        code=code,
        title=title,
        external_ref="",
        category="",
        checksum="",
        retries=0,
        active=False,
        priority=0,
        segment="",
        status=ProfileGroupStatus.NEW,
    )


class ProfileGroupRule(Protocol):
    """A rule a profile group must pass. Check returns its problems, or none."""

    def check(self, item: ProfileGroup) -> list[str]: ...


@dataclass
class ProfileGroupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ProfileGroup) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileGroupCodeLengthRule:
    max_length: int

    def check(self, item: ProfileGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileGroupCategoryLengthRule:
    max_length: int

    def check(self, item: ProfileGroup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileGroupRequiredCategoryRule:
    message: str

    def check(self, item: ProfileGroup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileGroupValidator:
    """Runs every rule of a profile group."""

    rules: list[ProfileGroupRule]

    def validate(self, item: ProfileGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_group_validator() -> ProfileGroupValidator:
    return ProfileGroupValidator(
        rules=[ProfileGroupRetriesRangeRule(min=80, max=1000), ProfileGroupCodeLengthRule(max_length=255), ProfileGroupCategoryLengthRule(max_length=1000), ProfileGroupRequiredCategoryRule(message="profile group needs a value")],
    )


class ProfileGroupStore(Protocol):
    """Keeps profile groups by code."""

    def find(self, code: str) -> ProfileGroup | None: ...

    def save(self, item: ProfileGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileGroup]: ...


@dataclass
class MemoryProfileGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileGroup]
    order: list[str]

    def find(self, code: str) -> ProfileGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileGroup) -> None:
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

    def list(self) -> list[ProfileGroup]:
        out: list[ProfileGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_group_store() -> ProfileGroupStore:
    return MemoryProfileGroupStore(items={}, order=[])


@dataclass
class CachedProfileGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileGroupStore
    entries: dict[str, ProfileGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileGroup]:
        return self.inner.list()


def new_cached_profile_group_store(inner: MemoryProfileGroupStore, ttl: int, clock: Clock) -> ProfileGroupStore:
    return CachedProfileGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileGroupQuery:
    """Selects profile groups. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileGroup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileGroup]) -> list[ProfileGroup]:
        matched: list[ProfileGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_groups(store: ProfileGroupStore, query: ProfileGroupQuery) -> list[ProfileGroup]:
    return query.apply(store.list())


class ProfileGroupModifier(Protocol):
    """One step of the profile group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileGroup, value: float) -> float: ...


@dataclass
class ProfileGroupPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ProfileGroup, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredProfileGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedProfileGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumProfileGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingProfileGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ProfileGroupEngine:
    """Runs the profile group steps in order and keeps a trace of each."""

    steps: list[ProfileGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileGroup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ProfileGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_group_engine(flags: Registry) -> ProfileGroupEngine:
    return ProfileGroupEngine(
        steps=[ProfileGroupPriorityOffsetAdjuster(weight=0.15), TieredProfileGroupAdjuster(bounds=[2291.0, 8040.0, 8057.0, 8867.0], rates=[1.01, 1.17, 1.12, 1.11]), FlaggedProfileGroupAdjuster(flags=flags, flag="profile-group-regional", percent=-1.7), MinimumProfileGroupAdjuster(minimum=4.9), RoundingProfileGroupAdjuster(step=1.0)],
        trace=[],
        floor=4.2,
        ceiling=94805.7,
    )


@dataclass
class ProfileGroupManager:
    """Moves profile groups through their life cycle and keeps a journal of what it did."""

    store: ProfileGroupStore
    validator: ProfileGroupValidator
    clock: Clock
    journal: list[str]
    engine: ProfileGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile group {code} not found")
        result = self.engine.price(item)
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


def new_profile_group_manager(store: ProfileGroupStore, clock: Clock, flags: Registry) -> ProfileGroupManager:
    return ProfileGroupManager(
        store=store,
        validator=default_profile_group_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_group_engine(flags),
    )


def profile_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_profile_group(score: float) -> str:
    """Names the band a profile group score falls in."""
    if score < 53.5:
        return "minimal"
    if score < 82.5:
        return "medium"
    return "elevated"


def probe_profile_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_profile_group_code(code: str) -> str:
    """Puts a profile group code in its canonical PG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PG-"):
        return clean
    return f"PG-{clean.replace(' ', '-')}"
