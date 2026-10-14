"""Strict parameter preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StrictParameterPreferenceStatus(StrEnum):
    """Where a strict parameter preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictParameterPreference:
    """One strict parameter preference, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    notes: str
    ratio: float
    batch_size: int
    country: str
    status: StrictParameterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictParameterPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictParameterPreferenceStatus) -> bool:
        match self.status:
            case StrictParameterPreferenceStatus.CREATED:
                match next_:
                    case StrictParameterPreferenceStatus.PUBLISHED:
                        return True
                return False
            case StrictParameterPreferenceStatus.VALIDATED:
                return next_ == StrictParameterPreferenceStatus.PUBLISHED or next_ == StrictParameterPreferenceStatus.RETIRED
            case StrictParameterPreferenceStatus.PUBLISHED:
                return next_ == StrictParameterPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: StrictParameterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict parameter preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict parameter preference'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.batch_size) * self.ratio, 2)

    def copy(self) -> StrictParameterPreference:
        return StrictParameterPreference(
            code=self.code,
            label=self.label,
            budget=self.budget,
            notes=self.notes,
            ratio=self.ratio,
            batch_size=self.batch_size,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_parameter_preference(code: str, label: str) -> StrictParameterPreference:
    """Starts a strict parameter preference in status created."""
    return StrictParameterPreference(
        code=code,
        label=label,
        budget=0.0,
        notes="",
        ratio=0.0,
        batch_size=0,
        country="",
        status=StrictParameterPreferenceStatus.CREATED,
    )


class StrictParameterPreferenceRule(Protocol):
    """A rule a strict parameter preference must pass. Check returns its problems, or none."""

    def check(self, item: StrictParameterPreference) -> list[str]: ...


@dataclass
class StrictParameterPreferenceRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictParameterPreference) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictParameterPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictParameterPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class StrictParameterPreferenceRequiredCountryRule:
    message: str

    def check(self, item: StrictParameterPreference) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterPreferenceValidator:
    """Runs every rule of a strict parameter preference."""

    rules: list[StrictParameterPreferenceRule]

    def validate(self, item: StrictParameterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictParameterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictParameterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_parameter_preference_validator() -> StrictParameterPreferenceValidator:
    return StrictParameterPreferenceValidator(
        rules=[StrictParameterPreferenceRatioRangeRule(min=4.0, max=4840.3), StrictParameterPreferenceAllowedCodeRule(allowed=["primary", "default", "pending"]), StrictParameterPreferenceRequiredCountryRule(message="strict parameter preference needs an entry")],
    )


class StrictParameterPreferenceStore(Protocol):
    """Keeps strict parameter preferences by code."""

    def find(self, code: str) -> StrictParameterPreference | None: ...

    def save(self, item: StrictParameterPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictParameterPreference]: ...


@dataclass
class MemoryStrictParameterPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictParameterPreference]
    order: list[str]

    def find(self, code: str) -> StrictParameterPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictParameterPreference) -> None:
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

    def list(self) -> list[StrictParameterPreference]:
        out: list[StrictParameterPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_parameter_preference_store() -> StrictParameterPreferenceStore:
    return MemoryStrictParameterPreferenceStore(items={}, order=[])


@dataclass
class CachedStrictParameterPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictParameterPreferenceStore
    entries: dict[str, StrictParameterPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictParameterPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictParameterPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictParameterPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictParameterPreference]:
        return self.inner.list()


def new_cached_strict_parameter_preference_store(
    inner: MemoryStrictParameterPreferenceStore,
    ttl: int,
    clock: Clock,
) -> StrictParameterPreferenceStore:
    return CachedStrictParameterPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictParameterPreferenceQuery:
    """Selects strict parameter preferences. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictParameterPreference) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictParameterPreference]) -> list[StrictParameterPreference]:
        matched: list[StrictParameterPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_parameter_preferences(
    store: StrictParameterPreferenceStore,
    query: StrictParameterPreferenceQuery,
) -> list[StrictParameterPreference]:
    return query.apply(store.list())


@dataclass
class StrictParameterPreferenceView:
    """How screens and exports show a strict parameter preference."""

    code_text: str
    label: str
    budget: str
    notes: str
    ratio: str
    batch_size: str
    country: str
    status_label: str


def to_strict_parameter_preference_view(item: StrictParameterPreference) -> StrictParameterPreferenceView:
    return StrictParameterPreferenceView(
        code_text=truncate(item.code, 120),
        label=item.label,
        budget=format(item.budget, ".2f"),
        notes=truncate(item.notes, 40),
        ratio=format(item.ratio, ".2f"),
        batch_size=str(item.batch_size),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_strict_parameter_preference_views(
    items: list[StrictParameterPreference],
) -> list[StrictParameterPreferenceView]:
    views: list[StrictParameterPreferenceView] = []
    for item in items:
        views.append(to_strict_parameter_preference_view(item))
    return views


def sum_strict_parameter_preference_view(view: StrictParameterPreferenceView) -> float:
    parsed_budget = float(view.budget)
    parsed_ratio = float(view.ratio)
    parsed_batch_size = int(view.batch_size)
    return parsed_budget + parsed_ratio + float(parsed_batch_size)


@dataclass
class StrictParameterPreferenceManager:
    """Moves strict parameter preferences through their life cycle and keeps a journal of what it did."""

    store: StrictParameterPreferenceStore
    validator: StrictParameterPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictParameterPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictParameterPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_strict_parameter_preference_manager(
    store: StrictParameterPreferenceStore,
    clock: Clock,
) -> StrictParameterPreferenceManager:
    return StrictParameterPreferenceManager(
        store=store,
        validator=default_strict_parameter_preference_validator(),
        clock=clock,
        journal=[],
    )


def strict_parameter_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_strict_parameter_preference_code(code: str) -> str:
    """Puts a strict parameter preference code in its canonical SPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPP-"):
        return clean
    return f"SPP-{clean.replace(' ', '-')}"


def classify_strict_parameter_preference(score: float) -> str:
    """Names the band a strict parameter preference score falls in."""
    if score < 13.2:
        return "medium"
    if score < 57.0:
        return "ok"
    if score < 96.1:
        return "high"
    return "elevated"


def strict_parameter_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
