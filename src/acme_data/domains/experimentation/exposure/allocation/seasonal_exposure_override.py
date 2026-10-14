"""Seasonal exposure overrides: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalExposureOverrideStatus(StrEnum):
    """Where a seasonal exposure override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalExposureOverride:
    """One seasonal exposure override, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    capacity: int
    locale: str
    active: bool
    phone: str
    minimum: float
    tags: list[str]
    status: SeasonalExposureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExposureOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalExposureOverrideStatus) -> bool:
        match self.status:
            case SeasonalExposureOverrideStatus.PROPOSED:
                return next_ == SeasonalExposureOverrideStatus.WITHDRAWN
            case SeasonalExposureOverrideStatus.APPROVED:
                return next_ == SeasonalExposureOverrideStatus.REJECTED
            case SeasonalExposureOverrideStatus.REJECTED:
                match next_:
                    case SeasonalExposureOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExposureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal exposure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.capacity) - self.minimum, 2)

    def copy(self) -> SeasonalExposureOverride:
        return SeasonalExposureOverride(
            code=self.code,
            name=self.name,
            country=self.country,
            capacity=self.capacity,
            locale=self.locale,
            active=self.active,
            phone=self.phone,
            minimum=self.minimum,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_exposure_override(code: str, name: str) -> SeasonalExposureOverride:
    """Starts a seasonal exposure override in status proposed."""
    return SeasonalExposureOverride(
        code=code,
        name=name,
        country="",
        capacity=0,
        locale="",
        active=False,
        phone="",
        minimum=0.0,
        tags=[],
        status=SeasonalExposureOverrideStatus.PROPOSED,
    )


class SeasonalExposureOverrideRule(Protocol):
    """A rule a seasonal exposure override must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExposureOverride) -> list[str]: ...


@dataclass
class SeasonalExposureOverrideRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalExposureOverride) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureOverrideRequiredNameRule:
    message: str

    def check(self, item: SeasonalExposureOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureOverrideTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalExposureOverride) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalExposureOverrideActiveGuardRule:
    limit: int

    def check(self, item: SeasonalExposureOverride) -> list[str]:
        if item.active and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalExposureOverrideNameLengthRule:
    max_length: int

    def check(self, item: SeasonalExposureOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExposureOverrideRequiredCountryRule:
    message: str

    def check(self, item: SeasonalExposureOverride) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureOverrideValidator:
    """Runs every rule of a seasonal exposure override."""

    rules: list[SeasonalExposureOverrideRule]

    def validate(self, item: SeasonalExposureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExposureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExposureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_exposure_override_validator() -> SeasonalExposureOverrideValidator:
    return SeasonalExposureOverrideValidator(
        rules=[SeasonalExposureOverrideRequiredLocaleRule(message="seasonal exposure override needs this field"), SeasonalExposureOverrideRequiredNameRule(message="seasonal exposure override needs an entry"), SeasonalExposureOverrideTagsLimitRule(max_count=80, banned=["strict"]), SeasonalExposureOverrideActiveGuardRule(limit=86400), SeasonalExposureOverrideNameLengthRule(max_length=3600), SeasonalExposureOverrideRequiredCountryRule(message="seasonal exposure override needs an entry")],
    )


class SeasonalExposureOverrideStore(Protocol):
    """Keeps seasonal exposure overrides by code."""

    def find(self, code: str) -> SeasonalExposureOverride | None: ...

    def save(self, item: SeasonalExposureOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExposureOverride]: ...


@dataclass
class MemorySeasonalExposureOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExposureOverride]
    order: list[str]

    def find(self, code: str) -> SeasonalExposureOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExposureOverride) -> None:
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

    def list(self) -> list[SeasonalExposureOverride]:
        out: list[SeasonalExposureOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_exposure_override_store() -> SeasonalExposureOverrideStore:
    return MemorySeasonalExposureOverrideStore(items={}, order=[])


@dataclass
class CachedSeasonalExposureOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExposureOverrideStore
    entries: dict[str, SeasonalExposureOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExposureOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExposureOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExposureOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExposureOverride]:
        return self.inner.list()


def new_cached_seasonal_exposure_override_store(
    inner: MemorySeasonalExposureOverrideStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExposureOverrideStore:
    return CachedSeasonalExposureOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExposureOverrideQuery:
    """Selects seasonal exposure overrides. Empty fields match all."""

    country: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExposureOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExposureOverride]) -> list[SeasonalExposureOverride]:
        matched: list[SeasonalExposureOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_exposure_overrides(
    store: SeasonalExposureOverrideStore,
    query: SeasonalExposureOverrideQuery,
) -> list[SeasonalExposureOverride]:
    return query.apply(store.list())


class SeasonalExposureOverrideFactor(Protocol):
    """One step of the seasonal exposure override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExposureOverride, value: float) -> float: ...


@dataclass
class PercentSeasonalExposureOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExposureOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalExposureOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExposureOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalExposureOverrideMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: SeasonalExposureOverride, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CountrySeasonalExposureOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SeasonalExposureOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalExposureOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExposureOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExposureOverrideEngine:
    """Runs the seasonal exposure override steps in order and keeps a trace of each."""

    steps: list[SeasonalExposureOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalExposureOverride) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExposureOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_exposure_override_engine(flags: Registry) -> SeasonalExposureOverrideEngine:
    return SeasonalExposureOverrideEngine(
        steps=[PercentSeasonalExposureOverrideAdjuster(percent=5.9), RoundingSeasonalExposureOverrideAdjuster(step=0.1), SeasonalExposureOverrideMinimumOffsetAdjuster(weight=1.22), CountrySeasonalExposureOverrideAdjuster(factors={"south": 1.32, "central": 0.91}), FlaggedSeasonalExposureOverrideAdjuster(flags=flags, flag="seasonal-exposure-override-adaptive", percent=-2.5)],
        trace=[],
        floor=3.4,
        ceiling=54387.5,
    )


@dataclass
class SeasonalExposureOverrideCoordinator:
    """Moves seasonal exposure overrides through their life cycle and keeps a journal of what it did."""

    store: SeasonalExposureOverrideStore
    validator: SeasonalExposureOverrideValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExposureOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal exposure override {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExposureOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal exposure override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExposureOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal exposure override {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_exposure_override_coordinator(
    store: SeasonalExposureOverrideStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExposureOverrideCoordinator:
    return SeasonalExposureOverrideCoordinator(
        store=store,
        validator=default_seasonal_exposure_override_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_exposure_override_engine(flags),
    )


def seasonal_exposure_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_seasonal_exposure_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-exposure-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_exposure_override_code(code: str) -> str:
    """Puts a seasonal exposure override code in its canonical SEO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEO-"):
        return clean
    return f"SEO-{clean.replace(' ', '-')}"


def seasonal_exposure_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
