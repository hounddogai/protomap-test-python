"""Global mapping entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalMappingEntryStatus(StrEnum):
    """Where a global mapping entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalMappingEntry:
    """A global mapping entry. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    accuracy: float
    category: str
    sequence: int
    status: GlobalMappingEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingEntryStatus) -> bool:
        match self.status:
            case GlobalMappingEntryStatus.CREATED:
                match next_:
                    case GlobalMappingEntryStatus.VALIDATED:
                        return True
                return False
            case GlobalMappingEntryStatus.VALIDATED:
                return next_ == GlobalMappingEntryStatus.RETIRED
            case GlobalMappingEntryStatus.PUBLISHED:
                match next_:
                    case GlobalMappingEntryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMappingEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(float(self.sequence) - self.accuracy, 2)

    def copy(self) -> GlobalMappingEntry:
        return GlobalMappingEntry(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            accuracy=self.accuracy,
            category=self.category,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_mapping_entry(code: str, label: str) -> GlobalMappingEntry:
    """Starts a global mapping entry in status created."""
    return GlobalMappingEntry(
        code=code,
        label=label,
        null_ratio=0.0,
        accuracy=0.0,
        category="",
        sequence=0,
        status=GlobalMappingEntryStatus.CREATED,
    )


class GlobalMappingEntryRule(Protocol):
    """A rule a global mapping entry must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMappingEntry) -> list[str]: ...


@dataclass
class GlobalMappingEntryAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: GlobalMappingEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is unknown"]
        return []


@dataclass
class GlobalMappingEntryCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalMappingEntry) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingEntryRequiredLabelRule:
    message: str

    def check(self, item: GlobalMappingEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingEntryCodePrefixRule:
    prefix: str

    def check(self, item: GlobalMappingEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalMappingEntryRequiredCodeRule:
    message: str

    def check(self, item: GlobalMappingEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingEntryRequiredCategoryRule:
    message: str

    def check(self, item: GlobalMappingEntry) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingEntryValidator:
    """Runs every rule of a global mapping entry."""

    rules: list[GlobalMappingEntryRule]

    def validate(self, item: GlobalMappingEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMappingEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMappingEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_mapping_entry_validator() -> GlobalMappingEntryValidator:
    return GlobalMappingEntryValidator(
        rules=[GlobalMappingEntryAllowedCategoryRule(allowed=["legacy"]), GlobalMappingEntryCategoryLengthRule(max_length=32), GlobalMappingEntryRequiredLabelRule(message="global mapping entry needs an entry"), GlobalMappingEntryCodePrefixRule(prefix="ACM"), GlobalMappingEntryRequiredCodeRule(message="global mapping entry needs a value"), GlobalMappingEntryRequiredCategoryRule(message="global mapping entry needs a value")],
    )


class GlobalMappingEntryStore(Protocol):
    """Keeps global mapping entries by code."""

    def find(self, code: str) -> GlobalMappingEntry | None: ...

    def save(self, item: GlobalMappingEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMappingEntry]: ...


@dataclass
class MemoryGlobalMappingEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMappingEntry]
    order: list[str]

    def find(self, code: str) -> GlobalMappingEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMappingEntry) -> None:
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

    def list(self) -> list[GlobalMappingEntry]:
        out: list[GlobalMappingEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_mapping_entry_store() -> GlobalMappingEntryStore:
    return MemoryGlobalMappingEntryStore(items={}, order=[])


@dataclass
class CachedGlobalMappingEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMappingEntryStore
    entries: dict[str, GlobalMappingEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMappingEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMappingEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMappingEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMappingEntry]:
        return self.inner.list()


def new_cached_global_mapping_entry_store(
    inner: MemoryGlobalMappingEntryStore,
    ttl: int,
    clock: Clock,
) -> GlobalMappingEntryStore:
    return CachedGlobalMappingEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMappingEntryQuery:
    """Selects global mapping entries. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMappingEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMappingEntry]) -> list[GlobalMappingEntry]:
        matched: list[GlobalMappingEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_mapping_entries(
    store: GlobalMappingEntryStore,
    query: GlobalMappingEntryQuery,
) -> list[GlobalMappingEntry]:
    return query.apply(store.list())


class GlobalMappingEntryStep(Protocol):
    """One step of the global mapping entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMappingEntry, value: float) -> float: ...


@dataclass
class FlaggedGlobalMappingEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalMappingEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalMappingEntryAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: GlobalMappingEntry, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingGlobalMappingEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMappingEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalMappingEntryEngine:
    """Runs the global mapping entry steps in order and keeps a trace of each."""

    steps: list[GlobalMappingEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalMappingEntry) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalMappingEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_mapping_entry_engine(flags: Registry) -> GlobalMappingEntryEngine:
    return GlobalMappingEntryEngine(
        steps=[FlaggedGlobalMappingEntryAdjuster(flags=flags, flag="global-mapping-entry-adaptive", percent=-9.0), GlobalMappingEntryAccuracyOffsetAdjuster(weight=1.39), RoundingGlobalMappingEntryAdjuster(step=5.0)],
        trace=[],
        floor=1.6,
        ceiling=55517.2,
    )


@dataclass
class GlobalMappingEntryView:
    """How screens and exports show a global mapping entry."""

    code: str
    label: str
    null_ratio: str
    accuracy: str
    category_text: str
    sequence_text: str
    status_label: str


def to_global_mapping_entry_view(item: GlobalMappingEntry) -> GlobalMappingEntryView:
    return GlobalMappingEntryView(
        code=item.code,
        label=truncate(item.label, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        category_text=item.category,
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_global_mapping_entry_views(items: list[GlobalMappingEntry]) -> list[GlobalMappingEntryView]:
    views: list[GlobalMappingEntryView] = []
    for item in items:
        views.append(to_global_mapping_entry_view(item))
    return views


def sum_global_mapping_entry_view(view: GlobalMappingEntryView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_accuracy = float(view.accuracy)
    parsed_sequence = int(view.sequence_text)
    return parsed_null_ratio + parsed_accuracy + float(parsed_sequence)


@dataclass
class GlobalMappingEntryCoordinator:
    """Moves global mapping entries through their life cycle and keeps a journal of what it did."""

    store: GlobalMappingEntryStore
    validator: GlobalMappingEntryValidator
    clock: Clock
    journal: list[str]
    engine: GlobalMappingEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalMappingEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalMappingEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping entry {code} not found")
        result = self.engine.run(item)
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


def new_global_mapping_entry_coordinator(
    store: GlobalMappingEntryStore,
    clock: Clock,
    flags: Registry,
) -> GlobalMappingEntryCoordinator:
    return GlobalMappingEntryCoordinator(
        store=store,
        validator=default_global_mapping_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_global_mapping_entry_engine(flags),
    )


def probe_global_mapping_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-mapping-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def global_mapping_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_global_mapping_entry_code(code: str) -> str:
    """Puts a global mapping entry code in its canonical GME- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GME-"):
        return clean
    return f"GME-{clean.replace(' ', '-')}"


def classify_global_mapping_entry(score: float) -> str:
    """Names the band a global mapping entry score falls in."""
    if score < 26.9:
        return "elevated"
    if score < 48.9:
        return "ok"
    if score < 96.6:
        return "critical"
    return "high"
