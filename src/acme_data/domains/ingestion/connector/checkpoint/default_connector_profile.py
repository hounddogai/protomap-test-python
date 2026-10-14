"""Default connector profiles: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class DefaultConnectorProfileStatus(StrEnum):
    """Where a default connector profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultConnectorProfile:
    """A default connector profile as the connector team keeps it."""

    code: str
    title: str
    revision: int
    timezone: str
    visible: bool
    category: str
    label: str
    amount: float
    priority: int
    null_ratio: float
    status: DefaultConnectorProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConnectorProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultConnectorProfileStatus) -> bool:
        match self.status:
            case DefaultConnectorProfileStatus.OPEN:
                return next_ == DefaultConnectorProfileStatus.IN_REVIEW or next_ == DefaultConnectorProfileStatus.REOPENED
            case DefaultConnectorProfileStatus.IN_REVIEW:
                match next_:
                    case DefaultConnectorProfileStatus.RESOLVED | DefaultConnectorProfileStatus.ARCHIVED:
                        return True
                return False
            case DefaultConnectorProfileStatus.RESOLVED:
                return next_ == DefaultConnectorProfileStatus.REOPENED or next_ == DefaultConnectorProfileStatus.ARCHIVED
            case DefaultConnectorProfileStatus.REOPENED:
                match next_:
                    case DefaultConnectorProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConnectorProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default connector profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.revision) * self.null_ratio, 2)

    def copy(self) -> DefaultConnectorProfile:
        return DefaultConnectorProfile(
            code=self.code,
            title=self.title,
            revision=self.revision,
            timezone=self.timezone,
            visible=self.visible,
            category=self.category,
            label=self.label,
            amount=self.amount,
            priority=self.priority,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_connector_profile(code: str, title: str) -> DefaultConnectorProfile:
    """Starts a default connector profile in status open."""
    return DefaultConnectorProfile(
        code=code,
        title=title,
        revision=0,
        timezone="",
        visible=False,
        category="",
        label="",
        amount=0.0,
        priority=0,
        null_ratio=0.0,
        status=DefaultConnectorProfileStatus.OPEN,
    )


class DefaultConnectorProfileRule(Protocol):
    """A rule a default connector profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConnectorProfile) -> list[str]: ...


@dataclass
class DefaultConnectorProfileAmountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultConnectorProfile) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConnectorProfileCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConnectorProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConnectorProfileTimezoneLengthRule:
    max_length: int

    def check(self, item: DefaultConnectorProfile) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConnectorProfileRequiredCategoryRule:
    message: str

    def check(self, item: DefaultConnectorProfile) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConnectorProfileNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultConnectorProfile) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConnectorProfileValidator:
    """Runs every rule of a default connector profile."""

    rules: list[DefaultConnectorProfileRule]

    def validate(self, item: DefaultConnectorProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConnectorProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConnectorProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_connector_profile_validator() -> DefaultConnectorProfileValidator:
    return DefaultConnectorProfileValidator(
        rules=[DefaultConnectorProfileAmountRangeRule(min=5.3, max=850.8), DefaultConnectorProfileCodeLengthRule(max_length=80), DefaultConnectorProfileTimezoneLengthRule(max_length=3600), DefaultConnectorProfileRequiredCategoryRule(message="default connector profile needs an entry"), DefaultConnectorProfileNullRatioRangeRule(min=0.3, max=3534.9)],
    )


class DefaultConnectorProfileStore(Protocol):
    """Keeps default connector profiles by code."""

    def find(self, code: str) -> DefaultConnectorProfile | None: ...

    def save(self, item: DefaultConnectorProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConnectorProfile]: ...


@dataclass
class MemoryDefaultConnectorProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConnectorProfile]
    order: list[str]

    def find(self, code: str) -> DefaultConnectorProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConnectorProfile) -> None:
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

    def list(self) -> list[DefaultConnectorProfile]:
        out: list[DefaultConnectorProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_connector_profile_store() -> DefaultConnectorProfileStore:
    return MemoryDefaultConnectorProfileStore(items={}, order=[])


@dataclass
class CachedDefaultConnectorProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConnectorProfileStore
    entries: dict[str, DefaultConnectorProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConnectorProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConnectorProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConnectorProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConnectorProfile]:
        return self.inner.list()


def new_cached_default_connector_profile_store(
    inner: MemoryDefaultConnectorProfileStore,
    ttl: int,
    clock: Clock,
) -> DefaultConnectorProfileStore:
    return CachedDefaultConnectorProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConnectorProfileQuery:
    """Selects default connector profiles. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConnectorProfile) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConnectorProfile]) -> list[DefaultConnectorProfile]:
        matched: list[DefaultConnectorProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_connector_profiles(
    store: DefaultConnectorProfileStore,
    query: DefaultConnectorProfileQuery,
) -> list[DefaultConnectorProfile]:
    return query.apply(store.list())


class DefaultConnectorProfileAdjuster(Protocol):
    """One step of the default connector profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConnectorProfile, value: float) -> float: ...


@dataclass
class PercentDefaultConnectorProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConnectorProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryDefaultConnectorProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: DefaultConnectorProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultConnectorProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConnectorProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultConnectorProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConnectorProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultConnectorProfileAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: DefaultConnectorProfile, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class DefaultConnectorProfileEngine:
    """Runs the default connector profile steps in order and keeps a trace of each."""

    steps: list[DefaultConnectorProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultConnectorProfile) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[DefaultConnectorProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_connector_profile_engine() -> DefaultConnectorProfileEngine:
    return DefaultConnectorProfileEngine(
        steps=[PercentDefaultConnectorProfileAdjuster(percent=-1.6), CategoryDefaultConnectorProfileAdjuster(factors={"north": 0.79}), TieredDefaultConnectorProfileAdjuster(bounds=[1488.0, 7220.0], rates=[0.82, 1.01]), CapDefaultConnectorProfileAdjuster(cap=27772.0), DefaultConnectorProfileAmountOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=4.6,
        ceiling=64273.8,
    )


def default_connector_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31038.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31038.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_connector_profile(score: float) -> str:
    """Names the band a default connector profile score falls in."""
    if score < 20.6:
        return "low"
    if score < 87.5:
        return "minimal"
    return "ok"


def default_connector_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_default_connector_profile_code(code: str) -> str:
    """Puts a default connector profile code in its canonical DCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCP-"):
        return clean
    return f"DCP-{clean.replace(' ', '-')}"
