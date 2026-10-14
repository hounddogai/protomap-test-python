"""Default dimension preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultDimensionPreferenceStatus(StrEnum):
    """Where a default dimension preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultDimensionPreference:
    """A default dimension preference as the dimension team keeps it."""

    code: str
    name: str
    freshness_hours: int
    currency: str
    channel: str
    status: DefaultDimensionPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDimensionPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDimensionPreferenceStatus) -> bool:
        match self.status:
            case DefaultDimensionPreferenceStatus.CREATED:
                match next_:
                    case DefaultDimensionPreferenceStatus.VALIDATED | DefaultDimensionPreferenceStatus.RETIRED:
                        return True
                return False
            case DefaultDimensionPreferenceStatus.VALIDATED:
                return next_ == DefaultDimensionPreferenceStatus.PUBLISHED
            case DefaultDimensionPreferenceStatus.PUBLISHED:
                return next_ == DefaultDimensionPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: DefaultDimensionPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dimension preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> DefaultDimensionPreference:
        return DefaultDimensionPreference(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            currency=self.currency,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_dimension_preference(code: str, name: str) -> DefaultDimensionPreference:
    """Starts a default dimension preference in status created."""
    return DefaultDimensionPreference(
        code=code,
        name=name,
        freshness_hours=0,
        currency="",
        channel="",
        status=DefaultDimensionPreferenceStatus.CREATED,
    )


class DefaultDimensionPreferenceRule(Protocol):
    """A rule a default dimension preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDimensionPreference) -> list[str]: ...


@dataclass
class DefaultDimensionPreferenceRequiredCodeRule:
    message: str

    def check(self, item: DefaultDimensionPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDimensionPreferenceRequiredCurrencyRule:
    message: str

    def check(self, item: DefaultDimensionPreference) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDimensionPreferenceCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultDimensionPreference) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDimensionPreferenceValidatorExtra:
    """Runs every rule of a default dimension preference."""

    rules: list[DefaultDimensionPreferenceRule]

    def validate(self, item: DefaultDimensionPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDimensionPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDimensionPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dimension_preference_validator() -> DefaultDimensionPreferenceValidatorExtra:
    return DefaultDimensionPreferenceValidatorExtra(
        rules=[DefaultDimensionPreferenceRequiredCodeRule(message="default dimension preference needs a value"), DefaultDimensionPreferenceRequiredCurrencyRule(message="default dimension preference needs a value"), DefaultDimensionPreferenceCurrencyLengthRule(max_length=80)],
    )


class DefaultDimensionPreferenceStore(Protocol):
    """Keeps default dimension preferences by code."""

    def find(self, code: str) -> DefaultDimensionPreference | None: ...

    def save(self, item: DefaultDimensionPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDimensionPreference]: ...


@dataclass
class MemoryDefaultDimensionPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDimensionPreference]
    order: list[str]

    def find(self, code: str) -> DefaultDimensionPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDimensionPreference) -> None:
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

    def list(self) -> list[DefaultDimensionPreference]:
        out: list[DefaultDimensionPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dimension_preference_store() -> DefaultDimensionPreferenceStore:
    return MemoryDefaultDimensionPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultDimensionPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDimensionPreferenceStore
    entries: dict[str, DefaultDimensionPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDimensionPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDimensionPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDimensionPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDimensionPreference]:
        return self.inner.list()


def new_cached_default_dimension_preference_store(
    inner: MemoryDefaultDimensionPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultDimensionPreferenceStore:
    return CachedDefaultDimensionPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDimensionPreferenceQuery:
    """Selects default dimension preferences. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDimensionPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDimensionPreference]) -> list[DefaultDimensionPreference]:
        matched: list[DefaultDimensionPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dimension_preferences(
    store: DefaultDimensionPreferenceStore,
    query: DefaultDimensionPreferenceQuery,
) -> list[DefaultDimensionPreference]:
    return query.apply(store.list())


@dataclass
class DefaultDimensionPreferenceView:
    """How screens and exports show a default dimension preference."""

    code_text: str
    name: str
    freshness_hours: str
    currency: str
    channel: str
    status_label: str


def to_default_dimension_preference_view(item: DefaultDimensionPreference) -> DefaultDimensionPreferenceView:
    return DefaultDimensionPreferenceView(
        code_text=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        currency=truncate(item.currency, 40),
        channel=truncate(item.channel, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_dimension_preference_views(
    items: list[DefaultDimensionPreference],
) -> list[DefaultDimensionPreferenceView]:
    views: list[DefaultDimensionPreferenceView] = []
    for item in items:
        views.append(to_default_dimension_preference_view(item))
    return views


def sum_default_dimension_preference_view(view: DefaultDimensionPreferenceView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


@dataclass
class DefaultDimensionPreferenceService:
    """Moves default dimension preferences through their life cycle and keeps a journal of what it did."""

    store: DefaultDimensionPreferenceStore
    validator: DefaultDimensionPreferenceValidatorExtra
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDimensionPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDimensionPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_default_dimension_preference_service(
    store: DefaultDimensionPreferenceStore,
    clock: Clock,
) -> DefaultDimensionPreferenceService:
    return DefaultDimensionPreferenceService(
        store=store,
        validator=default_default_dimension_preference_validator(),
        clock=clock,
        journal=[],
    )


def default_dimension_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_default_dimension_preference_code(code: str) -> str:
    """Puts a default dimension preference code in its canonical DDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDP-"):
        return clean
    return f"DDP-{clean.replace(' ', '-')}"


def merge_default_dimension_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_dimension_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
