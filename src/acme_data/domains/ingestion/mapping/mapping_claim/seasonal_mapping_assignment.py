"""Seasonal mapping assignments: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalMappingAssignmentStatus(StrEnum):
    """Where a seasonal mapping assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalMappingAssignment:
    """One seasonal mapping assignment, with what the planners need to act on it."""

    code: str
    name: str
    phone: str
    description: str
    weight: float
    threshold: float
    summary: str
    feature_name: str
    freshness_hours: int
    timezone: str
    status: SeasonalMappingAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMappingAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMappingAssignmentStatus) -> bool:
        match self.status:
            case SeasonalMappingAssignmentStatus.PLANNED:
                return next_ == SeasonalMappingAssignmentStatus.CANCELLED
            case SeasonalMappingAssignmentStatus.SCHEDULED:
                return next_ == SeasonalMappingAssignmentStatus.CANCELLED
            case SeasonalMappingAssignmentStatus.IN_PROGRESS:
                return next_ == SeasonalMappingAssignmentStatus.COMPLETED or next_ == SeasonalMappingAssignmentStatus.CANCELLED
            case SeasonalMappingAssignmentStatus.COMPLETED:
                return next_ == SeasonalMappingAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalMappingAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal mapping assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.weight * float(self.freshness_hours), 2)

    def copy(self) -> SeasonalMappingAssignment:
        return SeasonalMappingAssignment(
            code=self.code,
            name=self.name,
            phone=self.phone,
            description=self.description,
            weight=self.weight,
            threshold=self.threshold,
            summary=self.summary,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_mapping_assignment(code: str, name: str) -> SeasonalMappingAssignment:
    """Starts a seasonal mapping assignment in status planned."""
    return SeasonalMappingAssignment(
        code=code,
        name=name,
        phone="",
        description="",
        weight=0.0,
        threshold=0.0,
        summary="",
        feature_name="",
        freshness_hours=0,
        timezone="",
        status=SeasonalMappingAssignmentStatus.PLANNED,
    )


class SeasonalMappingAssignmentRule(Protocol):
    """A rule a seasonal mapping assignment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMappingAssignment) -> list[str]: ...


@dataclass
class SeasonalMappingAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMappingAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMappingAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalMappingAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMappingAssignmentAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: SeasonalMappingAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is too long"]
        return []


@dataclass
class SeasonalMappingAssignmentRequiredPhoneRule:
    message: str

    def check(self, item: SeasonalMappingAssignment) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingAssignmentNameLengthRule:
    max_length: int

    def check(self, item: SeasonalMappingAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMappingAssignmentRequiredCodeRule:
    message: str

    def check(self, item: SeasonalMappingAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingAssignmentValidator:
    """Runs every rule of a seasonal mapping assignment."""

    rules: list[SeasonalMappingAssignmentRule]

    def validate(self, item: SeasonalMappingAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMappingAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMappingAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_mapping_assignment_validator() -> SeasonalMappingAssignmentValidator:
    return SeasonalMappingAssignmentValidator(
        rules=[SeasonalMappingAssignmentCodePrefixRule(prefix="X"), SeasonalMappingAssignmentCodeLengthRule(max_length=86400), SeasonalMappingAssignmentAllowedFeatureNameRule(allowed=["scheduled", "regional"]), SeasonalMappingAssignmentRequiredPhoneRule(message="seasonal mapping assignment needs a value"), SeasonalMappingAssignmentNameLengthRule(max_length=1000), SeasonalMappingAssignmentRequiredCodeRule(message="seasonal mapping assignment needs a value")],
    )


class SeasonalMappingAssignmentStore(Protocol):
    """Keeps seasonal mapping assignments by code."""

    def find(self, code: str) -> SeasonalMappingAssignment | None: ...

    def save(self, item: SeasonalMappingAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMappingAssignment]: ...


@dataclass
class MemorySeasonalMappingAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMappingAssignment]
    order: list[str]

    def find(self, code: str) -> SeasonalMappingAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMappingAssignment) -> None:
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

    def list(self) -> list[SeasonalMappingAssignment]:
        out: list[SeasonalMappingAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_mapping_assignment_store() -> SeasonalMappingAssignmentStore:
    return MemorySeasonalMappingAssignmentStore(items={}, order=[])


@dataclass
class CachedSeasonalMappingAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMappingAssignmentStore
    entries: dict[str, SeasonalMappingAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMappingAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMappingAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMappingAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMappingAssignment]:
        return self.inner.list()


def new_cached_seasonal_mapping_assignment_store(
    inner: MemorySeasonalMappingAssignmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMappingAssignmentStore:
    return CachedSeasonalMappingAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMappingAssignmentQuery:
    """Selects seasonal mapping assignments. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMappingAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMappingAssignment]) -> list[SeasonalMappingAssignment]:
        matched: list[SeasonalMappingAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_mapping_assignments(
    store: SeasonalMappingAssignmentStore,
    query: SeasonalMappingAssignmentQuery,
) -> list[SeasonalMappingAssignment]:
    return query.apply(store.list())


@dataclass
class SeasonalMappingAssignmentView:
    """How screens and exports show a seasonal mapping assignment."""

    code: str
    name: str
    phone: str
    description: str
    weight_text: str
    threshold: str
    summary: str
    feature_name: str
    freshness_hours: str
    timezone_text: str
    status_label: str


def to_seasonal_mapping_assignment_view(item: SeasonalMappingAssignment) -> SeasonalMappingAssignmentView:
    return SeasonalMappingAssignmentView(
        code=item.code,
        name=item.name,
        phone=item.phone,
        description=truncate(item.description, 80),
        weight_text=format(item.weight, ".2f"),
        threshold=format(item.threshold, ".2f"),
        summary=item.summary,
        feature_name=item.feature_name,
        freshness_hours=str(item.freshness_hours),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_mapping_assignment_views(
    items: list[SeasonalMappingAssignment],
) -> list[SeasonalMappingAssignmentView]:
    views: list[SeasonalMappingAssignmentView] = []
    for item in items:
        views.append(to_seasonal_mapping_assignment_view(item))
    return views


def sum_seasonal_mapping_assignment_view(view: SeasonalMappingAssignmentView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_weight + parsed_threshold + float(parsed_freshness_hours)


@dataclass
class SeasonalMappingAssignmentReport:
    """Totals of seasonal mapping assignments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_mapping_assignment_report(
    title: str,
    items: list[SeasonalMappingAssignment],
    clock: Clock,
) -> SeasonalMappingAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalMappingAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalMappingAssignmentDesk:
    """Moves seasonal mapping assignments through their life cycle and keeps a journal of what it did."""

    store: SeasonalMappingAssignmentStore
    validator: SeasonalMappingAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal mapping assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMappingAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal mapping assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMappingAssignmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_seasonal_mapping_assignment_desk(
    store: SeasonalMappingAssignmentStore,
    clock: Clock,
) -> SeasonalMappingAssignmentDesk:
    return SeasonalMappingAssignmentDesk(
        store=store,
        validator=default_seasonal_mapping_assignment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_seasonal_mapping_assignment_code(code: str) -> str:
    """Puts a seasonal mapping assignment code in its canonical SMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMA-"):
        return clean
    return f"SMA-{clean.replace(' ', '-')}"


def probe_seasonal_mapping_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-mapping-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_mapping_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71015.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71015.0:
            break
        spent += amount
        accepted += 1
    return accepted
