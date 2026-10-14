"""Access request batches: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestBatchStatus(StrEnum):
    """Where a access request batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestBatch:
    """One access request batch, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    ceiling: float
    null_ratio: float
    attributes: dict[str, str]
    notes: str
    column: str
    sequence: int
    status: AccessRequestBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestBatchStatus) -> bool:
        match self.status:
            case AccessRequestBatchStatus.CREATED:
                match next_:
                    case AccessRequestBatchStatus.RETIRED:
                        return True
                return False
            case AccessRequestBatchStatus.VALIDATED:
                match next_:
                    case AccessRequestBatchStatus.PUBLISHED | AccessRequestBatchStatus.RETIRED:
                        return True
                return False
            case AccessRequestBatchStatus.PUBLISHED:
                return next_ == AccessRequestBatchStatus.RETIRED
        return False

    def move_to(self, next_: AccessRequestBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * self.ceiling, 2)

    def copy(self) -> AccessRequestBatch:
        return AccessRequestBatch(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            notes=self.notes,
            column=self.column,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_batch(code: str, label: str) -> AccessRequestBatch:
    """Starts a access request batch in status created."""
    return AccessRequestBatch(
        code=code,
        label=label,
        duration_minutes=0,
        ceiling=0.0,
        null_ratio=0.0,
        attributes={},
        notes="",
        column="",
        sequence=0,
        status=AccessRequestBatchStatus.CREATED,
    )


class AccessRequestBatchRule(Protocol):
    """A rule a access request batch must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestBatch) -> list[str]: ...


@dataclass
class AccessRequestBatchCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBatchRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestBatchLabelLengthRule:
    max_length: int

    def check(self, item: AccessRequestBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBatchNotesLengthRule:
    max_length: int

    def check(self, item: AccessRequestBatch) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBatchValidator:
    """Runs every rule of a access request batch."""

    rules: list[AccessRequestBatchRule]

    def validate(self, item: AccessRequestBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_batch_validator() -> AccessRequestBatchValidator:
    return AccessRequestBatchValidator(
        rules=[AccessRequestBatchCodeLengthRule(max_length=32), AccessRequestBatchRequiredLabelRule(message="access request batch needs this field"), AccessRequestBatchLabelLengthRule(max_length=120), AccessRequestBatchNotesLengthRule(max_length=64)],
    )


class AccessRequestBatchStore(Protocol):
    """Keeps access request batches by code."""

    def find(self, code: str) -> AccessRequestBatch | None: ...

    def save(self, item: AccessRequestBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestBatch]: ...


@dataclass
class MemoryAccessRequestBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestBatch]
    order: list[str]

    def find(self, code: str) -> AccessRequestBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestBatch) -> None:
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

    def list(self) -> list[AccessRequestBatch]:
        out: list[AccessRequestBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_batch_store() -> AccessRequestBatchStore:
    return MemoryAccessRequestBatchStore(items={}, order=[])


@dataclass
class CachedAccessRequestBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestBatchStore
    entries: dict[str, AccessRequestBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestBatch]:
        return self.inner.list()


def new_cached_access_request_batch_store(
    inner: MemoryAccessRequestBatchStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestBatchStore:
    return CachedAccessRequestBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestBatchQuery:
    """Selects access request batches. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestBatch]) -> list[AccessRequestBatch]:
        matched: list[AccessRequestBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_batches(
    store: AccessRequestBatchStore,
    query: AccessRequestBatchQuery,
) -> list[AccessRequestBatch]:
    return query.apply(store.list())


class AccessRequestBatchModifier(Protocol):
    """One step of the access request batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestBatch, value: float) -> float: ...


@dataclass
class TieredAccessRequestBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelAccessRequestBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AccessRequestBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAccessRequestBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAccessRequestBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAccessRequestBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AccessRequestBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: AccessRequestBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class AccessRequestBatchEngine:
    """Runs the access request batch steps in order and keeps a trace of each."""

    steps: list[AccessRequestBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AccessRequestBatch) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[AccessRequestBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_access_request_batch_engine() -> AccessRequestBatchEngine:
    return AccessRequestBatchEngine(
        steps=[TieredAccessRequestBatchAdjuster(bounds=[734.0, 6138.0], rates=[0.94, 1.07]), LabelAccessRequestBatchAdjuster(factors={"central": 1.14, "west": 0.81, "south": 1.25}), RoundingAccessRequestBatchAdjuster(step=5.0), CapAccessRequestBatchAdjuster(cap=15068.0), MinimumAccessRequestBatchAdjuster(minimum=7.8), AccessRequestBatchNullRatioOffsetAdjuster(weight=0.81)],
        trace=[],
        floor=2.7,
        ceiling=17967.9,
    )


@dataclass
class AccessRequestBatchReport:
    """Totals of access request batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_access_request_batch_report(
    title: str,
    items: list[AccessRequestBatch],
    clock: Clock,
) -> AccessRequestBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def access_request_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_access_request_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40376.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40376.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_access_request_batch_code(code: str) -> str:
    """Puts a access request batch code in its canonical ARB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARB-"):
        return clean
    return f"ARB-{clean.replace(' ', '-')}"
