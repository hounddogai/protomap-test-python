"""Batched metric notices: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedMetricNoticeStatus(StrEnum):
    """Where a batched metric notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedMetricNotice:
    """A batched metric notice as the metric team keeps it."""

    code: str
    title: str
    starts_at: int
    batch_size: int
    version: int
    floor_value: float
    sequence: int
    sample_rate: float
    cost: float
    row_count: int
    summary: str
    status: BatchedMetricNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMetricNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedMetricNoticeStatus) -> bool:
        match self.status:
            case BatchedMetricNoticeStatus.PROPOSED:
                return next_ == BatchedMetricNoticeStatus.APPROVED or next_ == BatchedMetricNoticeStatus.WITHDRAWN
            case BatchedMetricNoticeStatus.APPROVED:
                match next_:
                    case BatchedMetricNoticeStatus.REJECTED | BatchedMetricNoticeStatus.WITHDRAWN:
                        return True
                return False
            case BatchedMetricNoticeStatus.REJECTED:
                match next_:
                    case BatchedMetricNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedMetricNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched metric notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(self.floor_value - float(self.row_count), 2)

    def copy(self) -> BatchedMetricNotice:
        return BatchedMetricNotice(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            batch_size=self.batch_size,
            version=self.version,
            floor_value=self.floor_value,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            cost=self.cost,
            row_count=self.row_count,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_metric_notice(code: str, title: str) -> BatchedMetricNotice:
    """Starts a batched metric notice in status proposed."""
    return BatchedMetricNotice(
        code=code,
        title=title,
        starts_at=0,
        batch_size=0,
        version=0,
        floor_value=0.0,
        sequence=0,
        sample_rate=0.0,
        cost=0.0,
        row_count=0,
        summary="",
        status=BatchedMetricNoticeStatus.PROPOSED,
    )


class BatchedMetricNoticeRule(Protocol):
    """A rule a batched metric notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMetricNotice) -> list[str]: ...


@dataclass
class BatchedMetricNoticeRequiredSummaryRule:
    message: str

    def check(self, item: BatchedMetricNotice) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricNoticeStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMetricNotice) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class BatchedMetricNoticeCodePrefixRule:
    prefix: str

    def check(self, item: BatchedMetricNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedMetricNoticeBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMetricNotice) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BatchedMetricNoticeCodeLengthRule:
    max_length: int

    def check(self, item: BatchedMetricNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMetricNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedMetricNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class BatchedMetricNoticeValidator:
    """Runs every rule of a batched metric notice."""

    rules: list[BatchedMetricNoticeRule]

    def validate(self, item: BatchedMetricNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedMetricNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMetricNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_metric_notice_validator() -> BatchedMetricNoticeValidator:
    return BatchedMetricNoticeValidator(
        rules=[BatchedMetricNoticeRequiredSummaryRule(message="batched metric notice needs an entry"), BatchedMetricNoticeStartsAtRangeRule(min=64, max=3600), BatchedMetricNoticeCodePrefixRule(prefix="ACM"), BatchedMetricNoticeBatchSizeRangeRule(min=80, max=1000), BatchedMetricNoticeCodeLengthRule(max_length=3600), BatchedMetricNoticeAllowedCodeRule(allowed=["legacy"])],
    )


class BatchedMetricNoticeStore(Protocol):
    """Keeps batched metric notices by code."""

    def find(self, code: str) -> BatchedMetricNotice | None: ...

    def save(self, item: BatchedMetricNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMetricNotice]: ...


@dataclass
class MemoryBatchedMetricNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMetricNotice]
    order: list[str]

    def find(self, code: str) -> BatchedMetricNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMetricNotice) -> None:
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

    def list(self) -> list[BatchedMetricNotice]:
        out: list[BatchedMetricNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_metric_notice_store() -> BatchedMetricNoticeStore:
    return MemoryBatchedMetricNoticeStore(items={}, order=[])


@dataclass
class CachedBatchedMetricNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMetricNoticeStore
    entries: dict[str, BatchedMetricNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMetricNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMetricNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMetricNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMetricNotice]:
        return self.inner.list()


def new_cached_batched_metric_notice_store(
    inner: MemoryBatchedMetricNoticeStore,
    ttl: int,
    clock: Clock,
) -> BatchedMetricNoticeStore:
    return CachedBatchedMetricNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMetricNoticeQuery:
    """Selects batched metric notices. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMetricNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMetricNotice]) -> list[BatchedMetricNotice]:
        matched: list[BatchedMetricNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_metric_notices(
    store: BatchedMetricNoticeStore,
    query: BatchedMetricNoticeQuery,
) -> list[BatchedMetricNotice]:
    return query.apply(store.list())


class BatchedMetricNoticeModifier(Protocol):
    """One step of the batched metric notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMetricNotice, value: float) -> float: ...


@dataclass
class RoundingBatchedMetricNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMetricNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedMetricNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMetricNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleBatchedMetricNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedMetricNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedMetricNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedMetricNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedMetricNoticeEngine:
    """Runs the batched metric notice steps in order and keeps a trace of each."""

    steps: list[BatchedMetricNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMetricNotice) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMetricNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_metric_notice_engine() -> BatchedMetricNoticeEngine:
    return BatchedMetricNoticeEngine(
        steps=[RoundingBatchedMetricNoticeAdjuster(step=0.1), MinimumBatchedMetricNoticeAdjuster(minimum=33.1), TitleBatchedMetricNoticeAdjuster(factors={"online": 1.09, "south": 0.87}), CapBatchedMetricNoticeAdjuster(cap=9931.0)],
        trace=[],
        floor=1.5,
        ceiling=48646.1,
    )


@dataclass
class BatchedMetricNoticeView:
    """How screens and exports show a batched metric notice."""

    code_text: str
    title: str
    starts_at_text: str
    batch_size: str
    version: str
    floor_value: str
    sequence: str
    sample_rate: str
    cost: str
    row_count: str
    summary: str
    status_label: str


def to_batched_metric_notice_view(item: BatchedMetricNotice) -> BatchedMetricNoticeView:
    return BatchedMetricNoticeView(
        code_text=item.code,
        title=item.title,
        starts_at_text=str(item.starts_at),
        batch_size=str(item.batch_size),
        version=str(item.version),
        floor_value=format(item.floor_value, ".2f"),
        sequence=str(item.sequence),
        sample_rate=format(item.sample_rate, ".2f"),
        cost=format(item.cost, ".2f"),
        row_count=str(item.row_count),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_batched_metric_notice_views(items: list[BatchedMetricNotice]) -> list[BatchedMetricNoticeView]:
    views: list[BatchedMetricNoticeView] = []
    for item in items:
        views.append(to_batched_metric_notice_view(item))
    return views


def sum_batched_metric_notice_view(view: BatchedMetricNoticeView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_batch_size = int(view.batch_size)
    parsed_version = int(view.version)
    return float(parsed_starts_at) + float(parsed_batch_size) + float(parsed_version)


@dataclass
class BatchedMetricNoticeService:
    """Moves batched metric notices through their life cycle and keeps a journal of what it did."""

    store: BatchedMetricNoticeStore
    validator: BatchedMetricNoticeValidator
    clock: Clock
    journal: list[str]
    engine: BatchedMetricNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched metric notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedMetricNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched metric notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedMetricNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched metric notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_metric_notice_service(store: BatchedMetricNoticeStore, clock: Clock) -> BatchedMetricNoticeService:
    return BatchedMetricNoticeService(
        store=store,
        validator=default_batched_metric_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_metric_notice_engine(),
    )


def batched_metric_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53309.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53309.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_metric_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_batched_metric_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-metric-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
