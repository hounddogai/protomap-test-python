"""Cell run preferences: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class CellRunPreferenceStatus(StrEnum):
    """Where a cell run preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunPreference:
    """A cell run preference as the cell run team keeps it."""

    code: str
    name: str
    minimum: float
    currency: str
    version: int
    ceiling: float
    status: CellRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunPreferenceStatus) -> bool:
        match self.status:
            case CellRunPreferenceStatus.PROPOSED:
                return next_ == CellRunPreferenceStatus.APPROVED or next_ == CellRunPreferenceStatus.WITHDRAWN
            case CellRunPreferenceStatus.APPROVED:
                match next_:
                    case CellRunPreferenceStatus.REJECTED:
                        return True
                return False
            case CellRunPreferenceStatus.REJECTED:
                return next_ == CellRunPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: CellRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.minimum + float(self.version), 2)

    def copy(self) -> CellRunPreference:
        return CellRunPreference(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            currency=self.currency,
            version=self.version,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_preference(code: str, name: str) -> CellRunPreference:
    """Starts a cell run preference in status proposed."""
    return CellRunPreference(
        code=code,
        name=name,
        minimum=0.0,
        currency="",
        version=0,
        ceiling=0.0,
        status=CellRunPreferenceStatus.PROPOSED,
    )


class CellRunPreferenceRule(Protocol):
    """A rule a cell run preference must pass. Check returns its problems, or none."""

    def check(self, item: CellRunPreference) -> list[str]: ...


@dataclass
class CellRunPreferenceVersionRangeRule:
    min: int
    max: int

    def check(self, item: CellRunPreference) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CellRunPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CellRunPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class CellRunPreferenceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CellRunPreference) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CellRunPreferenceRequiredCodeRule:
    message: str

    def check(self, item: CellRunPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunPreferenceRequiredNameRule:
    message: str

    def check(self, item: CellRunPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunPreferenceValidator:
    """Runs every rule of a cell run preference."""

    rules: list[CellRunPreferenceRule]

    def validate(self, item: CellRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_preference_validator() -> CellRunPreferenceValidator:
    return CellRunPreferenceValidator(
        rules=[CellRunPreferenceVersionRangeRule(min=16, max=86400), CellRunPreferenceAllowedCodeRule(allowed=[]), CellRunPreferenceMinimumRangeRule(min=2.5, max=4488.7), CellRunPreferenceRequiredCodeRule(message="cell run preference needs a value"), CellRunPreferenceRequiredNameRule(message="cell run preference needs an entry")],
    )


class CellRunPreferenceStore(Protocol):
    """Keeps cell run preferences by code."""

    def find(self, code: str) -> CellRunPreference | None: ...

    def save(self, item: CellRunPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunPreference]: ...


@dataclass
class MemoryCellRunPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunPreference]
    order: list[str]

    def find(self, code: str) -> CellRunPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunPreference) -> None:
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

    def list(self) -> list[CellRunPreference]:
        out: list[CellRunPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_preference_store() -> CellRunPreferenceStore:
    return MemoryCellRunPreferenceStore(items={}, order=[])


@dataclass
class CachedCellRunPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunPreferenceStore
    entries: dict[str, CellRunPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunPreference]:
        return self.inner.list()


def new_cached_cell_run_preference_store(
    inner: MemoryCellRunPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CellRunPreferenceStore:
    return CachedCellRunPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunPreferenceQuery:
    """Selects cell run preferences. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunPreference]) -> list[CellRunPreference]:
        matched: list[CellRunPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_preferences(
    store: CellRunPreferenceStore,
    query: CellRunPreferenceQuery,
) -> list[CellRunPreference]:
    return query.apply(store.list())


@dataclass
class CellRunPreferenceDesk:
    """Moves cell run preferences through their life cycle and keeps a journal of what it did."""

    store: CellRunPreferenceStore
    validator: CellRunPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunPreferenceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunPreferenceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_cell_run_preference_desk(store: CellRunPreferenceStore, clock: Clock) -> CellRunPreferenceDesk:
    return CellRunPreferenceDesk(
        store=store,
        validator=default_cell_run_preference_validator(),
        clock=clock,
        journal=[],
    )


def normalize_cell_run_preference_code(code: str) -> str:
    """Puts a cell run preference code in its canonical CRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRP-"):
        return clean
    return f"CRP-{clean.replace(' ', '-')}"


def classify_cell_run_preference(score: float) -> str:
    """Names the band a cell run preference score falls in."""
    if score < 12.6:
        return "critical"
    if score < 25.2:
        return "ok"
    return "medium"
