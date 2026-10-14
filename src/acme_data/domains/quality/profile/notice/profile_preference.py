"""Profile preferences: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfilePreferenceStatus(StrEnum):
    """Where a profile preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ProfilePreference:
    """A profile preference. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    priority: int
    tags: list[str]
    attributes: dict[str, str]
    locale: str
    cost: float
    active: bool
    job_id: str
    category: str
    status: ProfilePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfilePreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ProfilePreferenceStatus) -> bool:
        match self.status:
            case ProfilePreferenceStatus.CREATED:
                return next_ == ProfilePreferenceStatus.VALIDATED
            case ProfilePreferenceStatus.VALIDATED:
                return next_ == ProfilePreferenceStatus.PUBLISHED
            case ProfilePreferenceStatus.PUBLISHED:
                return next_ == ProfilePreferenceStatus.RETIRED
        return False

    def move_to(self, next_: ProfilePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.priority) * self.cost, 2)

    def copy(self) -> ProfilePreference:
        return ProfilePreference(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            priority=self.priority,
            tags=self.tags,
            attributes=self.attributes,
            locale=self.locale,
            cost=self.cost,
            active=self.active,
            job_id=self.job_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_profile_preference(code: str, title: str) -> ProfilePreference:
    """Starts a profile preference in status created."""
    return ProfilePreference(
        code=code,
        title=title,
        contact_email="",
        priority=0,
        tags=[],
        attributes={},
        locale="",
        cost=0.0,
        active=False,
        job_id="",
        category="",
        status=ProfilePreferenceStatus.CREATED,
    )


class ProfilePreferenceRule(Protocol):
    """A rule a profile preference must pass. Check returns its problems, or none."""

    def check(self, item: ProfilePreference) -> list[str]: ...


@dataclass
class ProfilePreferencePriorityRangeRule:
    min: int
    max: int

    def check(self, item: ProfilePreference) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfilePreferenceContactEmailLengthRule:
    max_length: int

    def check(self, item: ProfilePreference) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfilePreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ProfilePreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfilePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ProfilePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfilePreferenceLocaleLengthRule:
    max_length: int

    def check(self, item: ProfilePreference) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfilePreferenceRequiredTitleRule:
    message: str

    def check(self, item: ProfilePreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfilePreferenceValidator:
    """Runs every rule of a profile preference."""

    rules: list[ProfilePreferenceRule]

    def validate(self, item: ProfilePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfilePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfilePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_preference_validator() -> ProfilePreferenceValidator:
    return ProfilePreferenceValidator(
        rules=[ProfilePreferencePriorityRangeRule(min=16, max=32), ProfilePreferenceContactEmailLengthRule(max_length=80), ProfilePreferenceTitleLengthRule(max_length=255), ProfilePreferenceCodeLengthRule(max_length=32), ProfilePreferenceLocaleLengthRule(max_length=32), ProfilePreferenceRequiredTitleRule(message="profile preference needs a value")],
    )


class ProfilePreferenceStore(Protocol):
    """Keeps profile preferences by code."""

    def find(self, code: str) -> ProfilePreference | None: ...

    def save(self, item: ProfilePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfilePreference]: ...


@dataclass
class MemoryProfilePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfilePreference]
    order: list[str]

    def find(self, code: str) -> ProfilePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfilePreference) -> None:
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

    def list(self) -> list[ProfilePreference]:
        out: list[ProfilePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_preference_store() -> ProfilePreferenceStore:
    return MemoryProfilePreferenceStore(items={}, order=[])


@dataclass
class CachedProfilePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfilePreferenceStore
    entries: dict[str, ProfilePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfilePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfilePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfilePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfilePreference]:
        return self.inner.list()


def new_cached_profile_preference_store(
    inner: MemoryProfilePreferenceStore,
    ttl: int,
    clock: Clock,
) -> ProfilePreferenceStore:
    return CachedProfilePreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfilePreferenceQuery:
    """Selects profile preferences. Empty fields match all."""

    locale: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfilePreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfilePreference]) -> list[ProfilePreference]:
        matched: list[ProfilePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_preferences(
    store: ProfilePreferenceStore,
    query: ProfilePreferenceQuery,
) -> list[ProfilePreference]:
    return query.apply(store.list())


class ProfilePreferenceAdjuster(Protocol):
    """One step of the profile preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfilePreference, value: float) -> float: ...


@dataclass
class MinimumProfilePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfilePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapProfilePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfilePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleProfilePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ProfilePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredProfilePreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfilePreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfilePreferencePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ProfilePreference, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentProfilePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfilePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ProfilePreferenceEngine:
    """Runs the profile preference steps in order and keeps a trace of each."""

    steps: list[ProfilePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfilePreference) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfilePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_preference_engine() -> ProfilePreferenceEngine:
    return ProfilePreferenceEngine(
        steps=[MinimumProfilePreferenceAdjuster(minimum=41.0), CapProfilePreferenceAdjuster(cap=26940.0), LocaleProfilePreferenceAdjuster(factors={"west": 0.96, "north": 1.21}), TieredProfilePreferenceAdjuster(bounds=[673.0, 4201.0, 6013.0, 8794.0], rates=[1.13, 0.82, 1.05, 0.96]), ProfilePreferencePriorityOffsetAdjuster(weight=0.23), PercentProfilePreferenceAdjuster(percent=-16.8)],
        trace=[],
        floor=1.5,
        ceiling=33323.7,
    )


@dataclass
class ProfilePreferenceView:
    """How screens and exports show a profile preference."""

    code: str
    title: str
    contact_email: str
    priority_text: str
    locale: str
    cost: str
    active_text: str
    job_id_text: str
    category: str
    status_label: str


def to_profile_preference_view(item: ProfilePreference) -> ProfilePreferenceView:
    return ProfilePreferenceView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 64),
        contact_email=item.contact_email,
        priority_text=str(item.priority),
        locale=item.locale,
        cost=format(item.cost, ".2f"),
        active_text=f"{item.active}",
        job_id_text=item.job_id,
        category=truncate(item.category, 40),
        status_label=f"{item.status}".upper(),
    )


def to_profile_preference_views(items: list[ProfilePreference]) -> list[ProfilePreferenceView]:
    views: list[ProfilePreferenceView] = []
    for item in items:
        views.append(to_profile_preference_view(item))
    return views


def sum_profile_preference_view(view: ProfilePreferenceView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_cost = float(view.cost)
    return float(parsed_priority) + parsed_cost


@dataclass
class ProfilePreferenceManager:
    """Moves profile preferences through their life cycle and keeps a journal of what it did."""

    store: ProfilePreferenceStore
    validator: ProfilePreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ProfilePreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfilePreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfilePreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile preference {code} not found")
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


def new_profile_preference_manager(store: ProfilePreferenceStore, clock: Clock) -> ProfilePreferenceManager:
    return ProfilePreferenceManager(
        store=store,
        validator=default_profile_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_preference_engine(),
    )


def profile_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6042.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6042.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_profile_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def profile_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
