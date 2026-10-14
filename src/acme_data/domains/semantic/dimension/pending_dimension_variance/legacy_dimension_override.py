"""Legacy dimension overrides: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LegacyDimensionOverrideStatus(StrEnum):
    """Where a legacy dimension override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyDimensionOverride:
    """One legacy dimension override, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    reviewer: str
    sequence: int
    phone: str
    minimum: float
    status: LegacyDimensionOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDimensionOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyDimensionOverrideStatus) -> bool:
        match self.status:
            case LegacyDimensionOverrideStatus.CREATED:
                return next_ == LegacyDimensionOverrideStatus.PUBLISHED or next_ == LegacyDimensionOverrideStatus.RETIRED
            case LegacyDimensionOverrideStatus.VALIDATED:
                return next_ == LegacyDimensionOverrideStatus.RETIRED
            case LegacyDimensionOverrideStatus.PUBLISHED:
                match next_:
                    case LegacyDimensionOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDimensionOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dimension override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy dimension override'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.minimum - float(self.sequence), 2)

    def copy(self) -> LegacyDimensionOverride:
        return LegacyDimensionOverride(
            code=self.code,
            name=self.name,
            drift=self.drift,
            reviewer=self.reviewer,
            sequence=self.sequence,
            phone=self.phone,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_dimension_override(code: str, name: str) -> LegacyDimensionOverride:
    """Starts a legacy dimension override in status created."""
    return LegacyDimensionOverride(
        code=code,
        name=name,
        drift=0.0,
        reviewer="",
        sequence=0,
        phone="",
        minimum=0.0,
        status=LegacyDimensionOverrideStatus.CREATED,
    )


class LegacyDimensionOverrideRule(Protocol):
    """A rule a legacy dimension override must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDimensionOverride) -> list[str]: ...


@dataclass
class LegacyDimensionOverridePhoneLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionOverride) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionOverrideNameLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionOverrideReviewerLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionOverride) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionOverrideDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyDimensionOverride) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyDimensionOverrideRequiredCodeRule:
    message: str

    def check(self, item: LegacyDimensionOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDimensionOverrideMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyDimensionOverride) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyDimensionOverrideValidator:
    """Runs every rule of a legacy dimension override."""

    rules: list[LegacyDimensionOverrideRule]

    def validate(self, item: LegacyDimensionOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDimensionOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDimensionOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dimension_override_validator() -> LegacyDimensionOverrideValidator:
    return LegacyDimensionOverrideValidator(
        rules=[LegacyDimensionOverridePhoneLengthRule(max_length=1000), LegacyDimensionOverrideNameLengthRule(max_length=86400), LegacyDimensionOverrideReviewerLengthRule(max_length=3600), LegacyDimensionOverrideDriftRangeRule(min=9.5, max=2378.4), LegacyDimensionOverrideRequiredCodeRule(message="legacy dimension override needs an entry"), LegacyDimensionOverrideMinimumRangeRule(min=9.9, max=720.7)],
    )


class LegacyDimensionOverrideStore(Protocol):
    """Keeps legacy dimension overrides by code."""

    def find(self, code: str) -> LegacyDimensionOverride | None: ...

    def save(self, item: LegacyDimensionOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDimensionOverride]: ...


@dataclass
class MemoryLegacyDimensionOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDimensionOverride]
    order: list[str]

    def find(self, code: str) -> LegacyDimensionOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDimensionOverride) -> None:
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

    def list(self) -> list[LegacyDimensionOverride]:
        out: list[LegacyDimensionOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dimension_override_store() -> LegacyDimensionOverrideStore:
    return MemoryLegacyDimensionOverrideStore(items={}, order=[])


@dataclass
class CachedLegacyDimensionOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDimensionOverrideStore
    entries: dict[str, LegacyDimensionOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDimensionOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDimensionOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDimensionOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDimensionOverride]:
        return self.inner.list()


def new_cached_legacy_dimension_override_store(
    inner: MemoryLegacyDimensionOverrideStore,
    ttl: int,
    clock: Clock,
) -> LegacyDimensionOverrideStore:
    return CachedLegacyDimensionOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDimensionOverrideQuery:
    """Selects legacy dimension overrides. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDimensionOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDimensionOverride]) -> list[LegacyDimensionOverride]:
        matched: list[LegacyDimensionOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dimension_overrides(
    store: LegacyDimensionOverrideStore,
    query: LegacyDimensionOverrideQuery,
) -> list[LegacyDimensionOverride]:
    return query.apply(store.list())


@dataclass
class LegacyDimensionOverrideView:
    """How screens and exports show a legacy dimension override."""

    code: str
    name: str
    drift: str
    reviewer_text: str
    sequence: str
    phone: str
    minimum: str
    status_label: str


def to_legacy_dimension_override_view(item: LegacyDimensionOverride) -> LegacyDimensionOverrideView:
    return LegacyDimensionOverrideView(
        code=truncate(item.code, 40),
        name=item.name,
        drift=format(item.drift, ".2f"),
        reviewer_text=item.reviewer,
        sequence=str(item.sequence),
        phone=truncate(item.phone, 80),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dimension_override_views(items: list[LegacyDimensionOverride]) -> list[LegacyDimensionOverrideView]:
    views: list[LegacyDimensionOverrideView] = []
    for item in items:
        views.append(to_legacy_dimension_override_view(item))
    return views


def sum_legacy_dimension_override_view(view: LegacyDimensionOverrideView) -> float:
    parsed_drift = float(view.drift)
    parsed_sequence = int(view.sequence)
    parsed_minimum = float(view.minimum)
    return parsed_drift + float(parsed_sequence) + parsed_minimum


@dataclass
class LegacyDimensionOverrideManager:
    """Moves legacy dimension overrides through their life cycle and keeps a journal of what it did."""

    store: LegacyDimensionOverrideStore
    validator: LegacyDimensionOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension override {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDimensionOverrideStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDimensionOverrideStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_dimension_override_manager(
    store: LegacyDimensionOverrideStore,
    clock: Clock,
) -> LegacyDimensionOverrideManager:
    return LegacyDimensionOverrideManager(
        store=store,
        validator=default_legacy_dimension_override_validator(),
        clock=clock,
        journal=[],
    )


def legacy_dimension_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27073.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27073.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_dimension_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_legacy_dimension_override(score: float) -> str:
    """Names the band a legacy dimension override score falls in."""
    if score < 31.7:
        return "medium"
    if score < 87.6:
        return "high"
    return "elevated"


def legacy_dimension_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
