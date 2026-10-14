"""Primary evaluation assignments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryEvaluationAssignmentStatus(StrEnum):
    """Where a primary evaluation assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryEvaluationAssignment:
    """A primary evaluation assignment. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    contact_email: str
    tags: list[str]
    attributes: dict[str, str]
    owner_team: str
    weight: float
    country: str
    channel: str
    partition: str
    status: PrimaryEvaluationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryEvaluationAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryEvaluationAssignmentStatus) -> bool:
        match self.status:
            case PrimaryEvaluationAssignmentStatus.NEW:
                match next_:
                    case PrimaryEvaluationAssignmentStatus.QUEUED:
                        return True
                return False
            case PrimaryEvaluationAssignmentStatus.QUEUED:
                return next_ == PrimaryEvaluationAssignmentStatus.DONE
            case PrimaryEvaluationAssignmentStatus.RUNNING:
                return next_ == PrimaryEvaluationAssignmentStatus.DONE
            case PrimaryEvaluationAssignmentStatus.DONE:
                match next_:
                    case PrimaryEvaluationAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryEvaluationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary evaluation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.weight + self.floor_value, 2)

    def copy(self) -> PrimaryEvaluationAssignment:
        return PrimaryEvaluationAssignment(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            contact_email=self.contact_email,
            tags=self.tags,
            attributes=self.attributes,
            owner_team=self.owner_team,
            weight=self.weight,
            country=self.country,
            channel=self.channel,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_evaluation_assignment(code: str, title: str) -> PrimaryEvaluationAssignment:
    """Starts a primary evaluation assignment in status new."""
    return PrimaryEvaluationAssignment(
        code=code,
        title=title,
        floor_value=0.0,
        contact_email="",
        tags=[],
        attributes={},
        owner_team="",
        weight=0.0,
        country="",
        channel="",
        partition="",
        status=PrimaryEvaluationAssignmentStatus.NEW,
    )


class PrimaryEvaluationAssignmentRule(Protocol):
    """A rule a primary evaluation assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]: ...


@dataclass
class PrimaryEvaluationAssignmentAllowedChannelRule:
    allowed: list[str]

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is too long"]
        return []


@dataclass
class PrimaryEvaluationAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryEvaluationAssignmentRequiredContactEmailRule:
    message: str

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryEvaluationAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryEvaluationAssignmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class PrimaryEvaluationAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryEvaluationAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryEvaluationAssignmentValidator:
    """Runs every rule of a primary evaluation assignment."""

    rules: list[PrimaryEvaluationAssignmentRule]

    def validate(self, item: PrimaryEvaluationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryEvaluationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryEvaluationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_evaluation_assignment_validator() -> PrimaryEvaluationAssignmentValidator:
    return PrimaryEvaluationAssignmentValidator(
        rules=[PrimaryEvaluationAssignmentAllowedChannelRule(allowed=[]), PrimaryEvaluationAssignmentRequiredCodeRule(message="primary evaluation assignment needs this field"), PrimaryEvaluationAssignmentRequiredContactEmailRule(message="primary evaluation assignment needs a value"), PrimaryEvaluationAssignmentTagsLimitRule(max_count=32, banned=["default", "global", "fallback"]), PrimaryEvaluationAssignmentFloorValueRangeRule(min=4.3, max=3332.3), PrimaryEvaluationAssignmentTitleLengthRule(max_length=32)],
    )


class PrimaryEvaluationAssignmentStore(Protocol):
    """Keeps primary evaluation assignments by code."""

    def find(self, code: str) -> PrimaryEvaluationAssignment | None: ...

    def save(self, item: PrimaryEvaluationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryEvaluationAssignment]: ...


@dataclass
class MemoryPrimaryEvaluationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryEvaluationAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryEvaluationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryEvaluationAssignment) -> None:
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

    def list(self) -> list[PrimaryEvaluationAssignment]:
        out: list[PrimaryEvaluationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_evaluation_assignment_store() -> PrimaryEvaluationAssignmentStore:
    return MemoryPrimaryEvaluationAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryEvaluationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryEvaluationAssignmentStore
    entries: dict[str, PrimaryEvaluationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryEvaluationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryEvaluationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryEvaluationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryEvaluationAssignment]:
        return self.inner.list()


def new_cached_primary_evaluation_assignment_store(
    inner: MemoryPrimaryEvaluationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryEvaluationAssignmentStore:
    return CachedPrimaryEvaluationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryEvaluationAssignmentQuery:
    """Selects primary evaluation assignments. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryEvaluationAssignment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryEvaluationAssignment]) -> list[PrimaryEvaluationAssignment]:
        matched: list[PrimaryEvaluationAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_evaluation_assignments(
    store: PrimaryEvaluationAssignmentStore,
    query: PrimaryEvaluationAssignmentQuery,
) -> list[PrimaryEvaluationAssignment]:
    return query.apply(store.list())


@dataclass
class PrimaryEvaluationAssignmentReport:
    """Totals of primary evaluation assignments by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_primary_evaluation_assignment_report(
    title: str,
    items: list[PrimaryEvaluationAssignment],
    clock: Clock,
) -> PrimaryEvaluationAssignmentReport:
    groups: dict[str, list[PrimaryEvaluationAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryEvaluationAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PrimaryEvaluationAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryEvaluationAssignmentCoordinator:
    """Moves primary evaluation assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryEvaluationAssignmentStore
    validator: PrimaryEvaluationAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary evaluation assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryEvaluationAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary evaluation assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryEvaluationAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_primary_evaluation_assignment_coordinator(
    store: PrimaryEvaluationAssignmentStore,
    clock: Clock,
) -> PrimaryEvaluationAssignmentCoordinator:
    return PrimaryEvaluationAssignmentCoordinator(
        store=store,
        validator=default_primary_evaluation_assignment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_evaluation_assignment_code(code: str) -> str:
    """Puts a primary evaluation assignment code in its canonical PEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEA-"):
        return clean
    return f"PEA-{clean.replace(' ', '-')}"


def primary_evaluation_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16064.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16064.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_primary_evaluation_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
