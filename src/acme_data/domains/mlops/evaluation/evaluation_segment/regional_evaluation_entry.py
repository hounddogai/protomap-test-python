"""Regional evaluation entries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalEvaluationEntryStatus(StrEnum):
    """Where a regional evaluation entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalEvaluationEntry:
    """A regional evaluation entry as the evaluation team keeps it."""

    code: str
    title: str
    weight: float
    ratio: float
    duration_minutes: int
    sequence: int
    priority: int
    status: RegionalEvaluationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalEvaluationEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalEvaluationEntryStatus) -> bool:
        match self.status:
            case RegionalEvaluationEntryStatus.REQUESTED:
                return next_ == RegionalEvaluationEntryStatus.GRANTED or next_ == RegionalEvaluationEntryStatus.REVOKED
            case RegionalEvaluationEntryStatus.GRANTED:
                return next_ == RegionalEvaluationEntryStatus.REVOKED
            case RegionalEvaluationEntryStatus.REVOKED:
                match next_:
                    case RegionalEvaluationEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalEvaluationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional evaluation entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) + self.ratio, 2)

    def copy(self) -> RegionalEvaluationEntry:
        return RegionalEvaluationEntry(
            code=self.code,
            title=self.title,
            weight=self.weight,
            ratio=self.ratio,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_evaluation_entry(code: str, title: str) -> RegionalEvaluationEntry:
    """Starts a regional evaluation entry in status requested."""
    return RegionalEvaluationEntry(
        code=code,
        title=title,
        weight=0.0,
        ratio=0.0,
        duration_minutes=0,
        sequence=0,
        priority=0,
        status=RegionalEvaluationEntryStatus.REQUESTED,
    )


class RegionalEvaluationEntryRule(Protocol):
    """A rule a regional evaluation entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalEvaluationEntry) -> list[str]: ...


@dataclass
class RegionalEvaluationEntrySequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalEvaluationEntry) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalEvaluationEntryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalEvaluationEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalEvaluationEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalEvaluationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class RegionalEvaluationEntryRequiredTitleRule:
    message: str

    def check(self, item: RegionalEvaluationEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalEvaluationEntryWeightRangeRule:
    min: float
    max: float

    def check(self, item: RegionalEvaluationEntry) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalEvaluationEntryValidator:
    """Runs every rule of a regional evaluation entry."""

    rules: list[RegionalEvaluationEntryRule]

    def validate(self, item: RegionalEvaluationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalEvaluationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalEvaluationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_evaluation_entry_validator() -> RegionalEvaluationEntryValidator:
    return RegionalEvaluationEntryValidator(
        rules=[RegionalEvaluationEntrySequenceRangeRule(min=16, max=86400), RegionalEvaluationEntryCodePrefixRule(prefix="X"), RegionalEvaluationEntryAllowedCodeRule(allowed=[]), RegionalEvaluationEntryRequiredTitleRule(message="regional evaluation entry needs this field"), RegionalEvaluationEntryWeightRangeRule(min=7.8, max=4296.4)],
    )


class RegionalEvaluationEntryStore(Protocol):
    """Keeps regional evaluation entries by code."""

    def find(self, code: str) -> RegionalEvaluationEntry | None: ...

    def save(self, item: RegionalEvaluationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalEvaluationEntry]: ...


@dataclass
class MemoryRegionalEvaluationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalEvaluationEntry]
    order: list[str]

    def find(self, code: str) -> RegionalEvaluationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalEvaluationEntry) -> None:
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

    def list(self) -> list[RegionalEvaluationEntry]:
        out: list[RegionalEvaluationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_evaluation_entry_store() -> RegionalEvaluationEntryStore:
    return MemoryRegionalEvaluationEntryStore(items={}, order=[])


@dataclass
class CachedRegionalEvaluationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalEvaluationEntryStore
    entries: dict[str, RegionalEvaluationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalEvaluationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalEvaluationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalEvaluationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalEvaluationEntry]:
        return self.inner.list()


def new_cached_regional_evaluation_entry_store(
    inner: MemoryRegionalEvaluationEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalEvaluationEntryStore:
    return CachedRegionalEvaluationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalEvaluationEntryQuery:
    """Selects regional evaluation entries. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalEvaluationEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalEvaluationEntry]) -> list[RegionalEvaluationEntry]:
        matched: list[RegionalEvaluationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_evaluation_entries(
    store: RegionalEvaluationEntryStore,
    query: RegionalEvaluationEntryQuery,
) -> list[RegionalEvaluationEntry]:
    return query.apply(store.list())


@dataclass
class RegionalEvaluationEntryView:
    """How screens and exports show a regional evaluation entry."""

    code: str
    title: str
    weight: str
    ratio_text: str
    duration_minutes: str
    sequence: str
    priority: str
    status_label: str


def to_regional_evaluation_entry_view(item: RegionalEvaluationEntry) -> RegionalEvaluationEntryView:
    return RegionalEvaluationEntryView(
        code=truncate(item.code, 120),
        title=item.title,
        weight=format(item.weight, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        duration_minutes=str(item.duration_minutes),
        sequence=str(item.sequence),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_regional_evaluation_entry_views(items: list[RegionalEvaluationEntry]) -> list[RegionalEvaluationEntryView]:
    views: list[RegionalEvaluationEntryView] = []
    for item in items:
        views.append(to_regional_evaluation_entry_view(item))
    return views


def sum_regional_evaluation_entry_view(view: RegionalEvaluationEntryView) -> float:
    parsed_weight = float(view.weight)
    parsed_ratio = float(view.ratio_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_weight + parsed_ratio + float(parsed_duration_minutes)


@dataclass
class RegionalEvaluationEntryReport:
    """Totals of regional evaluation entries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_regional_evaluation_entry_report(
    title: str,
    items: list[RegionalEvaluationEntry],
    clock: Clock,
) -> RegionalEvaluationEntryReport:
    groups: dict[str, list[RegionalEvaluationEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalEvaluationEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return RegionalEvaluationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalEvaluationEntryService:
    """Moves regional evaluation entries through their life cycle and keeps a journal of what it did."""

    store: RegionalEvaluationEntryStore
    validator: RegionalEvaluationEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalEvaluationEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalEvaluationEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_regional_evaluation_entry_service(
    store: RegionalEvaluationEntryStore,
    clock: Clock,
) -> RegionalEvaluationEntryService:
    return RegionalEvaluationEntryService(
        store=store,
        validator=default_regional_evaluation_entry_validator(),
        clock=clock,
        journal=[],
    )


def classify_regional_evaluation_entry(score: float) -> str:
    """Names the band a regional evaluation entry score falls in."""
    if score < 5.4:
        return "elevated"
    if score < 9.0:
        return "minimal"
    return "high"


def regional_evaluation_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36712.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36712.0:
            break
        spent += amount
        accepted += 1
    return accepted
