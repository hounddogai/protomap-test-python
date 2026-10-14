"""Guardrail assignments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailAssignmentStatus(StrEnum):
    """Where a guardrail assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailAssignment:
    """One guardrail assignment, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    amount: float
    retries: int
    status: GuardrailAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailAssignmentStatus) -> bool:
        match self.status:
            case GuardrailAssignmentStatus.CREATED:
                match next_:
                    case GuardrailAssignmentStatus.VALIDATED | GuardrailAssignmentStatus.RETIRED:
                        return True
                return False
            case GuardrailAssignmentStatus.VALIDATED:
                match next_:
                    case GuardrailAssignmentStatus.PUBLISHED | GuardrailAssignmentStatus.RETIRED:
                        return True
                return False
            case GuardrailAssignmentStatus.PUBLISHED:
                return next_ == GuardrailAssignmentStatus.RETIRED
        return False

    def move_to(self, next_: GuardrailAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'guardrail assignment'} {self.code}"

    def net_volume(self) -> float:
        return round(self.amount * float(self.retries), 2)

    def copy(self) -> GuardrailAssignment:
        return GuardrailAssignment(
            code=self.code,
            title=self.title,
            region=self.region,
            amount=self.amount,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_guardrail_assignment(code: str, title: str) -> GuardrailAssignment:
    """Starts a guardrail assignment in status created."""
    return GuardrailAssignment(
        code=code,
        title=title,
        region="",
        amount=0.0,
        retries=0,
        status=GuardrailAssignmentStatus.CREATED,
    )


class GuardrailAssignmentRule(Protocol):
    """A rule a guardrail assignment must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailAssignment) -> list[str]: ...


@dataclass
class GuardrailAssignmentRequiredCodeRule:
    message: str

    def check(self, item: GuardrailAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailAssignmentRegionLengthRule:
    max_length: int

    def check(self, item: GuardrailAssignment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: GuardrailAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailAssignmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailAssignment) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailAssignmentValidator:
    """Runs every rule of a guardrail assignment."""

    rules: list[GuardrailAssignmentRule]

    def validate(self, item: GuardrailAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_assignment_validator() -> GuardrailAssignmentValidator:
    return GuardrailAssignmentValidator(
        rules=[GuardrailAssignmentRequiredCodeRule(message="guardrail assignment needs this field"), GuardrailAssignmentCodeLengthRule(max_length=1000), GuardrailAssignmentRegionLengthRule(max_length=80), GuardrailAssignmentTitleLengthRule(max_length=3600), GuardrailAssignmentRetriesRangeRule(min=32, max=64)],
    )


class GuardrailAssignmentStore(Protocol):
    """Keeps guardrail assignments by code."""

    def find(self, code: str) -> GuardrailAssignment | None: ...

    def save(self, item: GuardrailAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailAssignment]: ...


@dataclass
class MemoryGuardrailAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailAssignment]
    order: list[str]

    def find(self, code: str) -> GuardrailAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailAssignment) -> None:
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

    def list(self) -> list[GuardrailAssignment]:
        out: list[GuardrailAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_assignment_store() -> GuardrailAssignmentStore:
    return MemoryGuardrailAssignmentStore(items={}, order=[])


@dataclass
class CachedGuardrailAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailAssignmentStore
    entries: dict[str, GuardrailAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailAssignment]:
        return self.inner.list()


def new_cached_guardrail_assignment_store(
    inner: MemoryGuardrailAssignmentStore,
    ttl: int,
    clock: Clock,
) -> GuardrailAssignmentStore:
    return CachedGuardrailAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GuardrailAssignmentQuery:
    """Selects guardrail assignments. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailAssignment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailAssignment]) -> list[GuardrailAssignment]:
        matched: list[GuardrailAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_assignments(
    store: GuardrailAssignmentStore,
    query: GuardrailAssignmentQuery,
) -> list[GuardrailAssignment]:
    return query.apply(store.list())


@dataclass
class GuardrailAssignmentReport:
    """Totals of guardrail assignments by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_guardrail_assignment_report(
    title: str,
    items: list[GuardrailAssignment],
    clock: Clock,
) -> GuardrailAssignmentReport:
    groups: dict[str, list[GuardrailAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GuardrailAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailAssignmentCoordinator:
    """Moves guardrail assignments through their life cycle and keeps a journal of what it did."""

    store: GuardrailAssignmentStore
    validator: GuardrailAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_guardrail_assignment_coordinator(
    store: GuardrailAssignmentStore,
    clock: Clock,
) -> GuardrailAssignmentCoordinator:
    return GuardrailAssignmentCoordinator(
        store=store,
        validator=default_guardrail_assignment_validator(),
        clock=clock,
        journal=[],
    )


def guardrail_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_guardrail_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def guardrail_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def guardrail_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
