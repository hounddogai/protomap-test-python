"""Replay assignments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ReplayAssignmentStatus(StrEnum):
    """Where a replay assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ReplayAssignment:
    """One replay assignment, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    region: str
    score: float
    job_id: str
    status: ReplayAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ReplayAssignmentStatus) -> bool:
        match self.status:
            case ReplayAssignmentStatus.PROPOSED:
                match next_:
                    case ReplayAssignmentStatus.REJECTED:
                        return True
                return False
            case ReplayAssignmentStatus.APPROVED:
                match next_:
                    case ReplayAssignmentStatus.REJECTED:
                        return True
                return False
            case ReplayAssignmentStatus.REJECTED:
                match next_:
                    case ReplayAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'replay assignment'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ReplayAssignment:
        return ReplayAssignment(
            code=self.code,
            name=self.name,
            visible=self.visible,
            region=self.region,
            score=self.score,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_replay_assignment(code: str, name: str) -> ReplayAssignment:
    """Starts a replay assignment in status proposed."""
    return ReplayAssignment(
        code=code,
        name=name,
        visible=False,
        region="",
        score=0.0,
        job_id="",
        status=ReplayAssignmentStatus.PROPOSED,
    )


class ReplayAssignmentRule(Protocol):
    """A rule a replay assignment must pass. Check returns its problems, or none."""

    def check(self, item: ReplayAssignment) -> list[str]: ...


@dataclass
class ReplayAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: ReplayAssignment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ReplayAssignmentRequiredCodeRule:
    message: str

    def check(self, item: ReplayAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayAssignmentRequiredNameRule:
    message: str

    def check(self, item: ReplayAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ReplayAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAssignmentRegionLengthRule:
    max_length: int

    def check(self, item: ReplayAssignment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAssignmentJobIdLengthRule:
    max_length: int

    def check(self, item: ReplayAssignment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAssignmentValidator:
    """Runs every rule of a replay assignment."""

    rules: list[ReplayAssignmentRule]

    def validate(self, item: ReplayAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_assignment_validator() -> ReplayAssignmentValidator:
    return ReplayAssignmentValidator(
        rules=[ReplayAssignmentScoreRangeRule(min=8.3, max=3821.9), ReplayAssignmentRequiredCodeRule(message="replay assignment needs this field"), ReplayAssignmentRequiredNameRule(message="replay assignment needs an entry"), ReplayAssignmentCodeLengthRule(max_length=80), ReplayAssignmentRegionLengthRule(max_length=120), ReplayAssignmentJobIdLengthRule(max_length=120)],
    )


class ReplayAssignmentStore(Protocol):
    """Keeps replay assignments by code."""

    def find(self, code: str) -> ReplayAssignment | None: ...

    def save(self, item: ReplayAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayAssignment]: ...


@dataclass
class MemoryReplayAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayAssignment]
    order: list[str]

    def find(self, code: str) -> ReplayAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayAssignment) -> None:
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

    def list(self) -> list[ReplayAssignment]:
        out: list[ReplayAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_assignment_store() -> ReplayAssignmentStore:
    return MemoryReplayAssignmentStore(items={}, order=[])


@dataclass
class CachedReplayAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayAssignmentStore
    entries: dict[str, ReplayAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayAssignment]:
        return self.inner.list()


def new_cached_replay_assignment_store(
    inner: MemoryReplayAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ReplayAssignmentStore:
    return CachedReplayAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayAssignmentQuery:
    """Selects replay assignments. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayAssignment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayAssignment]) -> list[ReplayAssignment]:
        matched: list[ReplayAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_assignments(store: ReplayAssignmentStore, query: ReplayAssignmentQuery) -> list[ReplayAssignment]:
    return query.apply(store.list())


@dataclass
class ReplayAssignmentView:
    """How screens and exports show a replay assignment."""

    code: str
    name_text: str
    visible_text: str
    region: str
    score: str
    job_id: str
    status_label: str


def to_replay_assignment_view(item: ReplayAssignment) -> ReplayAssignmentView:
    return ReplayAssignmentView(
        code=truncate(item.code, 64),
        name_text=item.name,
        visible_text=f"{item.visible}",
        region=item.region,
        score=format(item.score, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_replay_assignment_views(items: list[ReplayAssignment]) -> list[ReplayAssignmentView]:
    views: list[ReplayAssignmentView] = []
    for item in items:
        views.append(to_replay_assignment_view(item))
    return views


def sum_replay_assignment_view(view: ReplayAssignmentView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class ReplayAssignmentCoordinator:
    """Moves replay assignments through their life cycle and keeps a journal of what it did."""

    store: ReplayAssignmentStore
    validator: ReplayAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_replay_assignment_coordinator(store: ReplayAssignmentStore, clock: Clock) -> ReplayAssignmentCoordinator:
    return ReplayAssignmentCoordinator(
        store=store,
        validator=default_replay_assignment_validator(),
        clock=clock,
        journal=[],
    )


def replay_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_replay_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_replay_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
