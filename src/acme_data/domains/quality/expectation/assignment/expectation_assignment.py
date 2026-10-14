"""Expectation assignments: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExpectationAssignmentStatus(StrEnum):
    """Where a expectation assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExpectationAssignment:
    """One expectation assignment, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    ratio: float
    minimum: float
    locale: str
    status: ExpectationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExpectationAssignmentStatus) -> bool:
        match self.status:
            case ExpectationAssignmentStatus.OPEN:
                return next_ == ExpectationAssignmentStatus.RESOLVED or next_ == ExpectationAssignmentStatus.REOPENED
            case ExpectationAssignmentStatus.IN_REVIEW:
                match next_:
                    case ExpectationAssignmentStatus.REOPENED:
                        return True
                return False
            case ExpectationAssignmentStatus.RESOLVED:
                return next_ == ExpectationAssignmentStatus.REOPENED or next_ == ExpectationAssignmentStatus.ARCHIVED
            case ExpectationAssignmentStatus.REOPENED:
                match next_:
                    case ExpectationAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.ratio + self.minimum, 2)

    def copy(self) -> ExpectationAssignment:
        return ExpectationAssignment(
            code=self.code,
            name=self.name,
            segment=self.segment,
            ratio=self.ratio,
            minimum=self.minimum,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_expectation_assignment(code: str, name: str) -> ExpectationAssignment:
    """Starts a expectation assignment in status open."""
    return ExpectationAssignment(
        code=code,
        name=name,
        segment="",
        ratio=0.0,
        minimum=0.0,
        locale="",
        status=ExpectationAssignmentStatus.OPEN,
    )


class ExpectationAssignmentRule(Protocol):
    """A rule a expectation assignment must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationAssignment) -> list[str]: ...


@dataclass
class ExpectationAssignmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationAssignment) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ExpectationAssignmentRequiredLocaleRule:
    message: str

    def check(self, item: ExpectationAssignment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationAssignmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationAssignment) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ExpectationAssignmentLocaleLengthRule:
    max_length: int

    def check(self, item: ExpectationAssignment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationAssignmentValidator:
    """Runs every rule of a expectation assignment."""

    rules: list[ExpectationAssignmentRule]

    def validate(self, item: ExpectationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_assignment_validator() -> ExpectationAssignmentValidator:
    return ExpectationAssignmentValidator(
        rules=[ExpectationAssignmentMinimumRangeRule(min=4.0, max=4879.6), ExpectationAssignmentRequiredLocaleRule(message="expectation assignment needs this field"), ExpectationAssignmentRatioRangeRule(min=1.2, max=1207.1), ExpectationAssignmentLocaleLengthRule(max_length=255)],
    )


class ExpectationAssignmentStore(Protocol):
    """Keeps expectation assignments by code."""

    def find(self, code: str) -> ExpectationAssignment | None: ...

    def save(self, item: ExpectationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationAssignment]: ...


@dataclass
class MemoryExpectationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationAssignment]
    order: list[str]

    def find(self, code: str) -> ExpectationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationAssignment) -> None:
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

    def list(self) -> list[ExpectationAssignment]:
        out: list[ExpectationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_assignment_store() -> ExpectationAssignmentStore:
    return MemoryExpectationAssignmentStore(items={}, order=[])


@dataclass
class CachedExpectationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationAssignmentStore
    entries: dict[str, ExpectationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationAssignment]:
        return self.inner.list()


def new_cached_expectation_assignment_store(
    inner: MemoryExpectationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ExpectationAssignmentStore:
    return CachedExpectationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationAssignmentQuery:
    """Selects expectation assignments. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationAssignment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationAssignment]) -> list[ExpectationAssignment]:
        matched: list[ExpectationAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_assignments(
    store: ExpectationAssignmentStore,
    query: ExpectationAssignmentQuery,
) -> list[ExpectationAssignment]:
    return query.apply(store.list())


@dataclass
class ExpectationAssignmentView:
    """How screens and exports show a expectation assignment."""

    code: str
    name_text: str
    segment: str
    ratio_text: str
    minimum: str
    locale: str
    status_label: str


def to_expectation_assignment_view(item: ExpectationAssignment) -> ExpectationAssignmentView:
    return ExpectationAssignmentView(
        code=item.code,
        name_text=item.name,
        segment=item.segment,
        ratio_text=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        locale=truncate(item.locale, 64),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_assignment_views(items: list[ExpectationAssignment]) -> list[ExpectationAssignmentView]:
    views: list[ExpectationAssignmentView] = []
    for item in items:
        views.append(to_expectation_assignment_view(item))
    return views


def sum_expectation_assignment_view(view: ExpectationAssignmentView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_minimum = float(view.minimum)
    return parsed_ratio + parsed_minimum


@dataclass
class ExpectationAssignmentReport:
    """Totals of expectation assignments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_expectation_assignment_report(
    title: str,
    items: list[ExpectationAssignment],
    clock: Clock,
) -> ExpectationAssignmentReport:
    groups: dict[str, list[ExpectationAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ExpectationAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationAssignmentManager:
    """Moves expectation assignments through their life cycle and keeps a journal of what it did."""

    store: ExpectationAssignmentStore
    validator: ExpectationAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_expectation_assignment_manager(
    store: ExpectationAssignmentStore,
    clock: Clock,
) -> ExpectationAssignmentManager:
    return ExpectationAssignmentManager(
        store=store,
        validator=default_expectation_assignment_validator(),
        clock=clock,
        journal=[],
    )


def probe_expectation_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_expectation_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_expectation_assignment_code(code: str) -> str:
    """Puts a expectation assignment code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"
