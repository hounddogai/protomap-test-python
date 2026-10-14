"""Lenient topic assignments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientTopicAssignmentStatus(StrEnum):
    """Where a lenient topic assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientTopicAssignment:
    """One lenient topic assignment, with what the planners need to act on it."""

    code: str
    title: str
    version: int
    notes: str
    accuracy: float
    status: LenientTopicAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicAssignmentStatus) -> bool:
        match self.status:
            case LenientTopicAssignmentStatus.CREATED:
                return next_ == LenientTopicAssignmentStatus.RETIRED
            case LenientTopicAssignmentStatus.VALIDATED:
                return next_ == LenientTopicAssignmentStatus.PUBLISHED or next_ == LenientTopicAssignmentStatus.RETIRED
            case LenientTopicAssignmentStatus.PUBLISHED:
                match next_:
                    case LenientTopicAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.accuracy - float(self.version), 2)

    def copy(self) -> LenientTopicAssignment:
        return LenientTopicAssignment(
            code=self.code,
            title=self.title,
            version=self.version,
            notes=self.notes,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_topic_assignment(code: str, title: str) -> LenientTopicAssignment:
    """Starts a lenient topic assignment in status created."""
    return LenientTopicAssignment(
        code=code,
        title=title,
        version=0,
        notes="",
        accuracy=0.0,
        status=LenientTopicAssignmentStatus.CREATED,
    )


class LenientTopicAssignmentRule(Protocol):
    """A rule a lenient topic assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicAssignment) -> list[str]: ...


@dataclass
class LenientTopicAssignmentRequiredNotesRule:
    message: str

    def check(self, item: LenientTopicAssignment) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicAssignmentRequiredCodeRule:
    message: str

    def check(self, item: LenientTopicAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicAssignmentAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LenientTopicAssignment) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class LenientTopicAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: LenientTopicAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicAssignmentValidator:
    """Runs every rule of a lenient topic assignment."""

    rules: list[LenientTopicAssignmentRule]

    def validate(self, item: LenientTopicAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientTopicAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_assignment_validator() -> LenientTopicAssignmentValidator:
    return LenientTopicAssignmentValidator(
        rules=[LenientTopicAssignmentRequiredNotesRule(message="lenient topic assignment needs an entry"), LenientTopicAssignmentRequiredCodeRule(message="lenient topic assignment needs this field"), LenientTopicAssignmentAccuracyRangeRule(min=2.1, max=1254.7), LenientTopicAssignmentTitleLengthRule(max_length=32)],
    )


class LenientTopicAssignmentStore(Protocol):
    """Keeps lenient topic assignments by code."""

    def find(self, code: str) -> LenientTopicAssignment | None: ...

    def save(self, item: LenientTopicAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTopicAssignment]: ...


@dataclass
class MemoryLenientTopicAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTopicAssignment]
    order: list[str]

    def find(self, code: str) -> LenientTopicAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTopicAssignment) -> None:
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

    def list(self) -> list[LenientTopicAssignment]:
        out: list[LenientTopicAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_topic_assignment_store() -> LenientTopicAssignmentStore:
    return MemoryLenientTopicAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientTopicAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTopicAssignmentStore
    entries: dict[str, LenientTopicAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTopicAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTopicAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTopicAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTopicAssignment]:
        return self.inner.list()


def new_cached_lenient_topic_assignment_store(
    inner: MemoryLenientTopicAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientTopicAssignmentStore:
    return CachedLenientTopicAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTopicAssignmentQuery:
    """Selects lenient topic assignments. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTopicAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTopicAssignment]) -> list[LenientTopicAssignment]:
        matched: list[LenientTopicAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_topic_assignments(
    store: LenientTopicAssignmentStore,
    query: LenientTopicAssignmentQuery,
) -> list[LenientTopicAssignment]:
    return query.apply(store.list())


@dataclass
class LenientTopicAssignmentView:
    """How screens and exports show a lenient topic assignment."""

    code: str
    title: str
    version_text: str
    notes: str
    accuracy_text: str
    status_label: str


def to_lenient_topic_assignment_view(item: LenientTopicAssignment) -> LenientTopicAssignmentView:
    return LenientTopicAssignmentView(
        code=item.code,
        title=truncate(item.title, 120),
        version_text=str(item.version),
        notes=item.notes,
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_topic_assignment_views(items: list[LenientTopicAssignment]) -> list[LenientTopicAssignmentView]:
    views: list[LenientTopicAssignmentView] = []
    for item in items:
        views.append(to_lenient_topic_assignment_view(item))
    return views


def sum_lenient_topic_assignment_view(view: LenientTopicAssignmentView) -> float:
    parsed_version = int(view.version_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_version) + parsed_accuracy


@dataclass
class LenientTopicAssignmentReport:
    """Totals of lenient topic assignments by title."""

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


def build_lenient_topic_assignment_report(
    title: str,
    items: list[LenientTopicAssignment],
    clock: Clock,
) -> LenientTopicAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientTopicAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_topic_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_lenient_topic_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-topic-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_topic_assignment_code(code: str) -> str:
    """Puts a lenient topic assignment code in its canonical LTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTA-"):
        return clean
    return f"LTA-{clean.replace(' ', '-')}"


def lenient_topic_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
