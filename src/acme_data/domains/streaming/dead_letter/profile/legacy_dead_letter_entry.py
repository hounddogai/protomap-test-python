"""Legacy dead letter entries: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LegacyDeadLetterEntryStatus(StrEnum):
    """Where a legacy dead letter entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyDeadLetterEntry:
    """A legacy dead letter entry. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    score: float
    retries: int
    dataset_id: str
    amount: float
    job_id: str
    region: str
    priority: int
    status: LegacyDeadLetterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeadLetterEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeadLetterEntryStatus) -> bool:
        match self.status:
            case LegacyDeadLetterEntryStatus.CREATED:
                match next_:
                    case LegacyDeadLetterEntryStatus.VALIDATED:
                        return True
                return False
            case LegacyDeadLetterEntryStatus.VALIDATED:
                match next_:
                    case LegacyDeadLetterEntryStatus.PUBLISHED | LegacyDeadLetterEntryStatus.RETIRED:
                        return True
                return False
            case LegacyDeadLetterEntryStatus.PUBLISHED:
                match next_:
                    case LegacyDeadLetterEntryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDeadLetterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dead letter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.priority) * self.score, 2)

    def copy(self) -> LegacyDeadLetterEntry:
        return LegacyDeadLetterEntry(
            code=self.code,
            name=self.name,
            archived=self.archived,
            score=self.score,
            retries=self.retries,
            dataset_id=self.dataset_id,
            amount=self.amount,
            job_id=self.job_id,
            region=self.region,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_dead_letter_entry(code: str, name: str) -> LegacyDeadLetterEntry:
    """Starts a legacy dead letter entry in status created."""
    return LegacyDeadLetterEntry(
        code=code,
        name=name,
        archived=False,
        score=0.0,
        retries=0,
        dataset_id="",
        amount=0.0,
        job_id="",
        region="",
        priority=0,
        status=LegacyDeadLetterEntryStatus.CREATED,
    )


class LegacyDeadLetterEntryRule(Protocol):
    """A rule a legacy dead letter entry must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeadLetterEntry) -> list[str]: ...


@dataclass
class LegacyDeadLetterEntryArchivedGuardRule:
    limit: float

    def check(self, item: LegacyDeadLetterEntry) -> list[str]:
        if item.archived and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while archived"]
        return []


@dataclass
class LegacyDeadLetterEntryCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDeadLetterEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDeadLetterEntryCodeLengthRule:
    max_length: int

    def check(self, item: LegacyDeadLetterEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeadLetterEntryRequiredJobIdRule:
    message: str

    def check(self, item: LegacyDeadLetterEntry) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeadLetterEntryValidator:
    """Runs every rule of a legacy dead letter entry."""

    rules: list[LegacyDeadLetterEntryRule]

    def validate(self, item: LegacyDeadLetterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeadLetterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeadLetterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dead_letter_entry_validator() -> LegacyDeadLetterEntryValidator:
    return LegacyDeadLetterEntryValidator(
        rules=[LegacyDeadLetterEntryArchivedGuardRule(limit=2.9), LegacyDeadLetterEntryCodePrefixRule(prefix="REF"), LegacyDeadLetterEntryCodeLengthRule(max_length=1000), LegacyDeadLetterEntryRequiredJobIdRule(message="legacy dead letter entry needs a value")],
    )


class LegacyDeadLetterEntryStore(Protocol):
    """Keeps legacy dead letter entries by code."""

    def find(self, code: str) -> LegacyDeadLetterEntry | None: ...

    def save(self, item: LegacyDeadLetterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeadLetterEntry]: ...


@dataclass
class MemoryLegacyDeadLetterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeadLetterEntry]
    order: list[str]

    def find(self, code: str) -> LegacyDeadLetterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeadLetterEntry) -> None:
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

    def list(self) -> list[LegacyDeadLetterEntry]:
        out: list[LegacyDeadLetterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dead_letter_entry_store() -> LegacyDeadLetterEntryStore:
    return MemoryLegacyDeadLetterEntryStore(items={}, order=[])


@dataclass
class CachedLegacyDeadLetterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeadLetterEntryStore
    entries: dict[str, LegacyDeadLetterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeadLetterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeadLetterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeadLetterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeadLetterEntry]:
        return self.inner.list()


def new_cached_legacy_dead_letter_entry_store(
    inner: MemoryLegacyDeadLetterEntryStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeadLetterEntryStore:
    return CachedLegacyDeadLetterEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeadLetterEntryQuery:
    """Selects legacy dead letter entries. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeadLetterEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeadLetterEntry]) -> list[LegacyDeadLetterEntry]:
        matched: list[LegacyDeadLetterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dead_letter_entries(
    store: LegacyDeadLetterEntryStore,
    query: LegacyDeadLetterEntryQuery,
) -> list[LegacyDeadLetterEntry]:
    return query.apply(store.list())


class LegacyDeadLetterEntryAdjuster(Protocol):
    """One step of the legacy dead letter entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDeadLetterEntry, value: float) -> float: ...


@dataclass
class FlaggedLegacyDeadLetterEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDeadLetterEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionLegacyDeadLetterEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LegacyDeadLetterEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyDeadLetterEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDeadLetterEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyDeadLetterEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDeadLetterEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyDeadLetterEntryEngine:
    """Runs the legacy dead letter entry steps in order and keeps a trace of each."""

    steps: list[LegacyDeadLetterEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyDeadLetterEntry) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[LegacyDeadLetterEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_dead_letter_entry_engine(flags: Registry) -> LegacyDeadLetterEntryEngine:
    return LegacyDeadLetterEntryEngine(
        steps=[FlaggedLegacyDeadLetterEntryAdjuster(flags=flags, flag="legacy-dead-letter-entry-batched", percent=6.4), RegionLegacyDeadLetterEntryAdjuster(factors={"west": 1.29, "east": 1.31}), MinimumLegacyDeadLetterEntryAdjuster(minimum=24.6), RoundingLegacyDeadLetterEntryAdjuster(step=0.1)],
        trace=[],
        floor=3.8,
        ceiling=46070.6,
    )


@dataclass
class LegacyDeadLetterEntryView:
    """How screens and exports show a legacy dead letter entry."""

    code: str
    name: str
    archived: str
    score: str
    retries: str
    dataset_id_text: str
    amount: str
    job_id: str
    region: str
    priority: str
    status_label: str


def to_legacy_dead_letter_entry_view(item: LegacyDeadLetterEntry) -> LegacyDeadLetterEntryView:
    return LegacyDeadLetterEntryView(
        code=item.code,
        name=truncate(item.name, 80),
        archived=f"{item.archived}",
        score=format(item.score, ".2f"),
        retries=str(item.retries),
        dataset_id_text=item.dataset_id,
        amount=format(item.amount, ".2f"),
        job_id=truncate(item.job_id, 64),
        region=item.region,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dead_letter_entry_views(items: list[LegacyDeadLetterEntry]) -> list[LegacyDeadLetterEntryView]:
    views: list[LegacyDeadLetterEntryView] = []
    for item in items:
        views.append(to_legacy_dead_letter_entry_view(item))
    return views


def sum_legacy_dead_letter_entry_view(view: LegacyDeadLetterEntryView) -> float:
    parsed_score = float(view.score)
    parsed_retries = int(view.retries)
    parsed_amount = float(view.amount)
    return parsed_score + float(parsed_retries) + parsed_amount


@dataclass
class LegacyDeadLetterEntryCoordinator:
    """Moves legacy dead letter entries through their life cycle and keeps a journal of what it did."""

    store: LegacyDeadLetterEntryStore
    validator: LegacyDeadLetterEntryValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDeadLetterEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDeadLetterEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDeadLetterEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter entry {code} not found")
        result = self.engine.compute(item)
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


def new_legacy_dead_letter_entry_coordinator(
    store: LegacyDeadLetterEntryStore,
    clock: Clock,
    flags: Registry,
) -> LegacyDeadLetterEntryCoordinator:
    return LegacyDeadLetterEntryCoordinator(
        store=store,
        validator=default_legacy_dead_letter_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dead_letter_entry_engine(flags),
    )


def legacy_dead_letter_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def legacy_dead_letter_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_dead_letter_entry(score: float) -> str:
    """Names the band a legacy dead letter entry score falls in."""
    if score < 4.6:
        return "watch"
    if score < 29.9:
        return "low"
    return "elevated"
