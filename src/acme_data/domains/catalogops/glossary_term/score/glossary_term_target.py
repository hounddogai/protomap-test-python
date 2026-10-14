"""Glossary term targets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class GlossaryTermTargetStatus(StrEnum):
    """Where a glossary term target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermTarget:
    """One glossary term target, with what the planners need to act on it."""

    code: str
    name: str
    minimum: float
    budget: float
    pinned: bool
    unit: str
    checksum: str
    status: GlossaryTermTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermTargetStatus) -> bool:
        match self.status:
            case GlossaryTermTargetStatus.OPEN:
                match next_:
                    case GlossaryTermTargetStatus.REOPENED | GlossaryTermTargetStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermTargetStatus.IN_REVIEW:
                return next_ == GlossaryTermTargetStatus.RESOLVED or next_ == GlossaryTermTargetStatus.ARCHIVED
            case GlossaryTermTargetStatus.RESOLVED:
                match next_:
                    case GlossaryTermTargetStatus.REOPENED:
                        return True
                return False
            case GlossaryTermTargetStatus.REOPENED:
                match next_:
                    case GlossaryTermTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(self.budget * self.minimum, 2)

    def copy(self) -> GlossaryTermTarget:
        return GlossaryTermTarget(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            budget=self.budget,
            pinned=self.pinned,
            unit=self.unit,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_glossary_term_target(code: str, name: str) -> GlossaryTermTarget:
    """Starts a glossary term target in status open."""
    return GlossaryTermTarget(
        code=code,
        name=name,
        minimum=0.0,
        budget=0.0,
        pinned=False,
        unit="",
        checksum="",
        status=GlossaryTermTargetStatus.OPEN,
    )


class GlossaryTermTargetRule(Protocol):
    """A rule a glossary term target must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermTarget) -> list[str]: ...


@dataclass
class GlossaryTermTargetRequiredChecksumRule:
    message: str

    def check(self, item: GlossaryTermTarget) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTargetPinnedGuardRule:
    limit: float

    def check(self, item: GlossaryTermTarget) -> list[str]:
        if item.pinned and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlossaryTermTargetCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlossaryTermTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class GlossaryTermTargetRequiredNameRule:
    message: str

    def check(self, item: GlossaryTermTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTargetRequiredUnitRule:
    message: str

    def check(self, item: GlossaryTermTarget) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTargetValidator:
    """Runs every rule of a glossary term target."""

    rules: list[GlossaryTermTargetRule]

    def validate(self, item: GlossaryTermTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_target_validator() -> GlossaryTermTargetValidator:
    return GlossaryTermTargetValidator(
        rules=[GlossaryTermTargetRequiredChecksumRule(message="glossary term target needs an entry"), GlossaryTermTargetPinnedGuardRule(limit=1.3), GlossaryTermTargetCodeLengthRule(max_length=64), GlossaryTermTargetAllowedCodeRule(allowed=[]), GlossaryTermTargetRequiredNameRule(message="glossary term target needs this field"), GlossaryTermTargetRequiredUnitRule(message="glossary term target needs a value")],
    )


class GlossaryTermTargetStore(Protocol):
    """Keeps glossary term targets by code."""

    def find(self, code: str) -> GlossaryTermTarget | None: ...

    def save(self, item: GlossaryTermTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermTarget]: ...


@dataclass
class MemoryGlossaryTermTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermTarget]
    order: list[str]

    def find(self, code: str) -> GlossaryTermTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermTarget) -> None:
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

    def list(self) -> list[GlossaryTermTarget]:
        out: list[GlossaryTermTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_target_store() -> GlossaryTermTargetStore:
    return MemoryGlossaryTermTargetStore(items={}, order=[])


@dataclass
class CachedGlossaryTermTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermTargetStore
    entries: dict[str, GlossaryTermTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermTarget]:
        return self.inner.list()


def new_cached_glossary_term_target_store(
    inner: MemoryGlossaryTermTargetStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermTargetStore:
    return CachedGlossaryTermTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermTargetQuery:
    """Selects glossary term targets. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermTarget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermTarget]) -> list[GlossaryTermTarget]:
        matched: list[GlossaryTermTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_targets(
    store: GlossaryTermTargetStore,
    query: GlossaryTermTargetQuery,
) -> list[GlossaryTermTarget]:
    return query.apply(store.list())


@dataclass
class GlossaryTermTargetDesk:
    """Moves glossary term targets through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermTargetStore
    validator: GlossaryTermTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term target {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_glossary_term_target_desk(store: GlossaryTermTargetStore, clock: Clock) -> GlossaryTermTargetDesk:
    return GlossaryTermTargetDesk(
        store=store,
        validator=default_glossary_term_target_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16827.0:
            break
        spent += amount
        accepted += 1
    return accepted


def glossary_term_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_glossary_term_target(score: float) -> str:
    """Names the band a glossary term target score falls in."""
    if score < 7.7:
        return "watch"
    if score < 67.6:
        return "critical"
    if score < 68.4:
        return "high"
    return "minimal"


def merge_glossary_term_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
