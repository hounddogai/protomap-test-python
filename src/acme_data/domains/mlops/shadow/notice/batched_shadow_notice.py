"""Batched shadow notices: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedShadowNoticeStatus(StrEnum):
    """Where a batched shadow notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedShadowNotice:
    """A batched shadow notice. Its code is unique within a tenant."""

    code: str
    name: str
    starts_at: int
    minimum: float
    duration_minutes: int
    segment: str
    tags: list[str]
    ratio: float
    rate: float
    status: BatchedShadowNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedShadowNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedShadowNoticeStatus) -> bool:
        match self.status:
            case BatchedShadowNoticeStatus.REQUESTED:
                match next_:
                    case BatchedShadowNoticeStatus.REVOKED | BatchedShadowNoticeStatus.EXPIRED:
                        return True
                return False
            case BatchedShadowNoticeStatus.GRANTED:
                return next_ == BatchedShadowNoticeStatus.REVOKED
            case BatchedShadowNoticeStatus.REVOKED:
                match next_:
                    case BatchedShadowNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedShadowNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched shadow notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) * self.ratio, 2)

    def copy(self) -> BatchedShadowNotice:
        return BatchedShadowNotice(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            tags=self.tags,
            ratio=self.ratio,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_shadow_notice(code: str, name: str) -> BatchedShadowNotice:
    """Starts a batched shadow notice in status requested."""
    return BatchedShadowNotice(
        code=code,
        name=name,
        starts_at=0,
        minimum=0.0,
        duration_minutes=0,
        segment="",
        tags=[],
        ratio=0.0,
        rate=0.0,
        status=BatchedShadowNoticeStatus.REQUESTED,
    )


class BatchedShadowNoticeRule(Protocol):
    """A rule a batched shadow notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedShadowNotice) -> list[str]: ...


@dataclass
class BatchedShadowNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedShadowNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class BatchedShadowNoticeMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedShadowNotice) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class BatchedShadowNoticeCodePrefixRule:
    prefix: str

    def check(self, item: BatchedShadowNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedShadowNoticeRequiredNameRule:
    message: str

    def check(self, item: BatchedShadowNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowNoticeValidator:
    """Runs every rule of a batched shadow notice."""

    rules: list[BatchedShadowNoticeRule]

    def validate(self, item: BatchedShadowNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedShadowNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedShadowNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_shadow_notice_validator() -> BatchedShadowNoticeValidator:
    return BatchedShadowNoticeValidator(
        rules=[BatchedShadowNoticeAllowedCodeRule(allowed=["pending", "tiered"]), BatchedShadowNoticeMinimumRangeRule(min=1.0, max=645.4), BatchedShadowNoticeCodePrefixRule(prefix="X"), BatchedShadowNoticeRequiredNameRule(message="batched shadow notice needs this field")],
    )


class BatchedShadowNoticeStore(Protocol):
    """Keeps batched shadow notices by code."""

    def find(self, code: str) -> BatchedShadowNotice | None: ...

    def save(self, item: BatchedShadowNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedShadowNotice]: ...


@dataclass
class MemoryBatchedShadowNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedShadowNotice]
    order: list[str]

    def find(self, code: str) -> BatchedShadowNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedShadowNotice) -> None:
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

    def list(self) -> list[BatchedShadowNotice]:
        out: list[BatchedShadowNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_shadow_notice_store() -> BatchedShadowNoticeStore:
    return MemoryBatchedShadowNoticeStore(items={}, order=[])


@dataclass
class CachedBatchedShadowNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedShadowNoticeStore
    entries: dict[str, BatchedShadowNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedShadowNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedShadowNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedShadowNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedShadowNotice]:
        return self.inner.list()


def new_cached_batched_shadow_notice_store(
    inner: MemoryBatchedShadowNoticeStore,
    ttl: int,
    clock: Clock,
) -> BatchedShadowNoticeStore:
    return CachedBatchedShadowNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedShadowNoticeQuery:
    """Selects batched shadow notices. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedShadowNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedShadowNotice]) -> list[BatchedShadowNotice]:
        matched: list[BatchedShadowNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_shadow_notices(
    store: BatchedShadowNoticeStore,
    query: BatchedShadowNoticeQuery,
) -> list[BatchedShadowNotice]:
    return query.apply(store.list())


class BatchedShadowNoticeAdjuster(Protocol):
    """One step of the batched shadow notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedShadowNotice, value: float) -> float: ...


@dataclass
class PercentBatchedShadowNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedShadowNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedShadowNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedShadowNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedShadowNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedShadowNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedShadowNoticeRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: BatchedShadowNotice, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class MinimumBatchedShadowNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedShadowNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedShadowNoticeEngine:
    """Runs the batched shadow notice steps in order and keeps a trace of each."""

    steps: list[BatchedShadowNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedShadowNotice) -> float:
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

    def evaluate_all(self, items: list[BatchedShadowNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_shadow_notice_engine() -> BatchedShadowNoticeEngine:
    return BatchedShadowNoticeEngine(
        steps=[PercentBatchedShadowNoticeAdjuster(percent=-24.9), TieredBatchedShadowNoticeAdjuster(bounds=[7428.0, 9813.0], rates=[1.14, 1.1]), CapBatchedShadowNoticeAdjuster(cap=14439.0), BatchedShadowNoticeRatioOffsetAdjuster(weight=0.85), MinimumBatchedShadowNoticeAdjuster(minimum=6.2)],
        trace=[],
        floor=2.7,
        ceiling=14294.4,
    )


@dataclass
class BatchedShadowNoticeView:
    """How screens and exports show a batched shadow notice."""

    code: str
    name: str
    starts_at_text: str
    minimum: str
    duration_minutes: str
    segment: str
    ratio: str
    rate: str
    status_label: str


def to_batched_shadow_notice_view(item: BatchedShadowNotice) -> BatchedShadowNoticeView:
    return BatchedShadowNoticeView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        starts_at_text=str(item.starts_at),
        minimum=format(item.minimum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        segment=item.segment,
        ratio=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_shadow_notice_views(items: list[BatchedShadowNotice]) -> list[BatchedShadowNoticeView]:
    views: list[BatchedShadowNoticeView] = []
    for item in items:
        views.append(to_batched_shadow_notice_view(item))
    return views


def sum_batched_shadow_notice_view(view: BatchedShadowNoticeView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_minimum = float(view.minimum)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_starts_at) + parsed_minimum + float(parsed_duration_minutes)


@dataclass
class BatchedShadowNoticeReport:
    """Totals of batched shadow notices by segment."""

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


def build_batched_shadow_notice_report(
    title: str,
    items: list[BatchedShadowNotice],
    clock: Clock,
) -> BatchedShadowNoticeReport:
    groups: dict[str, list[BatchedShadowNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedShadowNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return BatchedShadowNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedShadowNoticeCoordinator:
    """Moves batched shadow notices through their life cycle and keeps a journal of what it did."""

    store: BatchedShadowNoticeStore
    validator: BatchedShadowNoticeValidator
    clock: Clock
    journal: list[str]
    engine: BatchedShadowNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedShadowNoticeStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedShadowNoticeStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_batched_shadow_notice_coordinator(
    store: BatchedShadowNoticeStore,
    clock: Clock,
) -> BatchedShadowNoticeCoordinator:
    return BatchedShadowNoticeCoordinator(
        store=store,
        validator=default_batched_shadow_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_shadow_notice_engine(),
    )


def probe_batched_shadow_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-shadow-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_shadow_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def batched_shadow_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_batched_shadow_notice(score: float) -> str:
    """Names the band a batched shadow notice score falls in."""
    if score < 2.8:
        return "elevated"
    if score < 17.4:
        return "medium"
    return "critical"
