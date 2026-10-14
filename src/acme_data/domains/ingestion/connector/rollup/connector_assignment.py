"""Connector assignments: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorAssignmentStatus(StrEnum):
    """Where a connector assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConnectorAssignment:
    """A connector assignment as the connector team keeps it."""

    code: str
    title: str
    job_id: str
    external_ref: str
    window_days: int
    discount: float
    status: ConnectorAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorAssignmentStatus) -> bool:
        match self.status:
            case ConnectorAssignmentStatus.CREATED:
                match next_:
                    case ConnectorAssignmentStatus.VALIDATED:
                        return True
                return False
            case ConnectorAssignmentStatus.VALIDATED:
                return next_ == ConnectorAssignmentStatus.PUBLISHED or next_ == ConnectorAssignmentStatus.RETIRED
            case ConnectorAssignmentStatus.PUBLISHED:
                match next_:
                    case ConnectorAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.discount + float(self.window_days), 2)

    def copy(self) -> ConnectorAssignment:
        return ConnectorAssignment(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            external_ref=self.external_ref,
            window_days=self.window_days,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_assignment(code: str, title: str) -> ConnectorAssignment:
    """Starts a connector assignment in status created."""
    return ConnectorAssignment(
        code=code,
        title=title,
        job_id="",
        external_ref="",
        window_days=0,
        discount=0.0,
        status=ConnectorAssignmentStatus.CREATED,
    )


class ConnectorAssignmentRule(Protocol):
    """A rule a connector assignment must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorAssignment) -> list[str]: ...


@dataclass
class ConnectorAssignmentRequiredTitleRule:
    message: str

    def check(self, item: ConnectorAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorAssignmentExternalRefLengthRule:
    max_length: int

    def check(self, item: ConnectorAssignment) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorAssignmentWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorAssignment) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorAssignmentRequiredJobIdRule:
    message: str

    def check(self, item: ConnectorAssignment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAssignmentJobIdLengthRule:
    max_length: int

    def check(self, item: ConnectorAssignment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorAssignmentValidator:
    """Runs every rule of a connector assignment."""

    rules: list[ConnectorAssignmentRule]

    def validate(self, item: ConnectorAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_assignment_validator() -> ConnectorAssignmentValidator:
    return ConnectorAssignmentValidator(
        rules=[ConnectorAssignmentRequiredTitleRule(message="connector assignment needs a value"), ConnectorAssignmentCodeLengthRule(max_length=16), ConnectorAssignmentExternalRefLengthRule(max_length=120), ConnectorAssignmentWindowDaysRangeRule(min=80, max=120), ConnectorAssignmentRequiredJobIdRule(message="connector assignment needs an entry"), ConnectorAssignmentJobIdLengthRule(max_length=86400)],
    )


class ConnectorAssignmentStore(Protocol):
    """Keeps connector assignments by code."""

    def find(self, code: str) -> ConnectorAssignment | None: ...

    def save(self, item: ConnectorAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorAssignment]: ...


@dataclass
class MemoryConnectorAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorAssignment]
    order: list[str]

    def find(self, code: str) -> ConnectorAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorAssignment) -> None:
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

    def list(self) -> list[ConnectorAssignment]:
        out: list[ConnectorAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_assignment_store() -> ConnectorAssignmentStore:
    return MemoryConnectorAssignmentStore(items={}, order=[])


@dataclass
class CachedConnectorAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorAssignmentStore
    entries: dict[str, ConnectorAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorAssignment]:
        return self.inner.list()


def new_cached_connector_assignment_store(
    inner: MemoryConnectorAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ConnectorAssignmentStore:
    return CachedConnectorAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConnectorAssignmentQuery:
    """Selects connector assignments. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorAssignment]) -> list[ConnectorAssignment]:
        matched: list[ConnectorAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_assignments(
    store: ConnectorAssignmentStore,
    query: ConnectorAssignmentQuery,
) -> list[ConnectorAssignment]:
    return query.apply(store.list())


class ConnectorAssignmentAdjuster(Protocol):
    """One step of the connector assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorAssignment, value: float) -> float: ...


@dataclass
class FlaggedConnectorAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapConnectorAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConnectorAssignmentEngine:
    """Runs the connector assignment steps in order and keeps a trace of each."""

    steps: list[ConnectorAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorAssignment) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ConnectorAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_assignment_engine(flags: Registry) -> ConnectorAssignmentEngine:
    return ConnectorAssignmentEngine(
        steps=[FlaggedConnectorAssignmentAdjuster(flags=flags, flag="connector-assignment-batched", percent=-6.1), MinimumConnectorAssignmentAdjuster(minimum=17.6), CapConnectorAssignmentAdjuster(cap=43588.0)],
        trace=[],
        floor=0.2,
        ceiling=14173.0,
    )


@dataclass
class ConnectorAssignmentReport:
    """Totals of connector assignments by title."""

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


def build_connector_assignment_report(
    title: str,
    items: list[ConnectorAssignment],
    clock: Clock,
) -> ConnectorAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorAssignmentWorkflow:
    """Moves connector assignments through their life cycle and keeps a journal of what it did."""

    store: ConnectorAssignmentStore
    validator: ConnectorAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector assignment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_connector_assignment_workflow(
    store: ConnectorAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> ConnectorAssignmentWorkflow:
    return ConnectorAssignmentWorkflow(
        store=store,
        validator=default_connector_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_assignment_engine(flags),
    )


def classify_connector_assignment(score: float) -> str:
    """Names the band a connector assignment score falls in."""
    if score < 31.6:
        return "low"
    if score < 43.9:
        return "critical"
    if score < 94.9:
        return "minimal"
    if score < 97.6:
        return "ok"
    return "elevated"


def connector_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_connector_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_connector_assignment_code(code: str) -> str:
    """Puts a connector assignment code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
