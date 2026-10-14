"""Schema requests: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaRequestStatus(StrEnum):
    """Where a schema request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SchemaRequest:
    """A schema request. Its code is unique within a tenant."""

    code: str
    title: str
    label: str
    maximum: float
    threshold: float
    pinned: bool
    attributes: dict[str, str]
    status: SchemaRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SchemaRequestStatus) -> bool:
        match self.status:
            case SchemaRequestStatus.NEW:
                match next_:
                    case SchemaRequestStatus.QUEUED:
                        return True
                return False
            case SchemaRequestStatus.QUEUED:
                match next_:
                    case SchemaRequestStatus.RUNNING | SchemaRequestStatus.FAILED:
                        return True
                return False
            case SchemaRequestStatus.RUNNING:
                return next_ == SchemaRequestStatus.DONE or next_ == SchemaRequestStatus.FAILED
            case SchemaRequestStatus.DONE:
                match next_:
                    case SchemaRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.maximum * self.threshold, 2)

    def copy(self) -> SchemaRequest:
        return SchemaRequest(
            code=self.code,
            title=self.title,
            label=self.label,
            maximum=self.maximum,
            threshold=self.threshold,
            pinned=self.pinned,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_request(code: str, title: str) -> SchemaRequest:
    """Starts a schema request in status new."""
    return SchemaRequest(
        code=code,
        title=title,
        label="",
        maximum=0.0,
        threshold=0.0,
        pinned=False,
        attributes={},
        status=SchemaRequestStatus.NEW,
    )


class SchemaRequestRule(Protocol):
    """A rule a schema request must pass. Check returns its problems, or none."""

    def check(self, item: SchemaRequest) -> list[str]: ...


@dataclass
class SchemaRequestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SchemaRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class SchemaRequestRequiredTitleRule:
    message: str

    def check(self, item: SchemaRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaRequestRequiredCodeRule:
    message: str

    def check(self, item: SchemaRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaRequestValidator:
    """Runs every rule of a schema request."""

    rules: list[SchemaRequestRule]

    def validate(self, item: SchemaRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_request_validator() -> SchemaRequestValidator:
    return SchemaRequestValidator(
        rules=[SchemaRequestAllowedLabelRule(allowed=["scheduled", "adaptive"]), SchemaRequestRequiredTitleRule(message="schema request needs this field"), SchemaRequestRequiredCodeRule(message="schema request needs a value")],
    )


class SchemaRequestStore(Protocol):
    """Keeps schema requests by code."""

    def find(self, code: str) -> SchemaRequest | None: ...

    def save(self, item: SchemaRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaRequest]: ...


@dataclass
class MemorySchemaRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaRequest]
    order: list[str]

    def find(self, code: str) -> SchemaRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaRequest) -> None:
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

    def list(self) -> list[SchemaRequest]:
        out: list[SchemaRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_request_store() -> SchemaRequestStore:
    return MemorySchemaRequestStore(items={}, order=[])


@dataclass
class CachedSchemaRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaRequestStore
    entries: dict[str, SchemaRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaRequest]:
        return self.inner.list()


def new_cached_schema_request_store(inner: MemorySchemaRequestStore, ttl: int, clock: Clock) -> SchemaRequestStore:
    return CachedSchemaRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaRequestQuery:
    """Selects schema requests. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaRequest]) -> list[SchemaRequest]:
        matched: list[SchemaRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_requests(store: SchemaRequestStore, query: SchemaRequestQuery) -> list[SchemaRequest]:
    return query.apply(store.list())


class SchemaRequestAdjuster(Protocol):
    """One step of the schema request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaRequest, value: float) -> float: ...


@dataclass
class TieredSchemaRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSchemaRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSchemaRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaRequestEngine:
    """Runs the schema request steps in order and keeps a trace of each."""

    steps: list[SchemaRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaRequest) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_request_engine() -> SchemaRequestEngine:
    return SchemaRequestEngine(
        steps=[TieredSchemaRequestAdjuster(bounds=[374.0, 6034.0, 7784.0], rates=[1.09, 0.95, 1.07]), MinimumSchemaRequestAdjuster(minimum=28.8), RoundingSchemaRequestAdjuster(step=0.5)],
        trace=[],
        floor=1.5,
        ceiling=63325.3,
    )


@dataclass
class SchemaRequestReport:
    """Totals of schema requests by title."""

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


def build_schema_request_report(title: str, items: list[SchemaRequest], clock: Clock) -> SchemaRequestReport:
    groups: dict[str, list[SchemaRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return SchemaRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaRequestService:
    """Moves schema requests through their life cycle and keeps a journal of what it did."""

    store: SchemaRequestStore
    validator: SchemaRequestValidator
    clock: Clock
    journal: list[str]
    engine: SchemaRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema request {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_schema_request_service(store: SchemaRequestStore, clock: Clock) -> SchemaRequestService:
    return SchemaRequestService(
        store=store,
        validator=default_schema_request_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_request_engine(),
    )


def schema_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_schema_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_schema_request_code(code: str) -> str:
    """Puts a schema request code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"
