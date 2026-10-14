"""Capped throttle mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedThrottleMappingStatus(StrEnum):
    """Where a capped throttle mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedThrottleMapping:
    """A capped throttle mapping. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    summary: str
    notes: str
    segment: str
    priority: int
    pinned: bool
    status: CappedThrottleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedThrottleMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedThrottleMappingStatus) -> bool:
        match self.status:
            case CappedThrottleMappingStatus.PROPOSED:
                match next_:
                    case CappedThrottleMappingStatus.WITHDRAWN:
                        return True
                return False
            case CappedThrottleMappingStatus.APPROVED:
                match next_:
                    case CappedThrottleMappingStatus.WITHDRAWN:
                        return True
                return False
            case CappedThrottleMappingStatus.REJECTED:
                return next_ == CappedThrottleMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedThrottleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped throttle mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(float(self.priority) * self.threshold, 2)

    def copy(self) -> CappedThrottleMapping:
        return CappedThrottleMapping(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            summary=self.summary,
            notes=self.notes,
            segment=self.segment,
            priority=self.priority,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_throttle_mapping(code: str, title: str) -> CappedThrottleMapping:
    """Starts a capped throttle mapping in status proposed."""
    return CappedThrottleMapping(
        code=code,
        title=title,
        threshold=0.0,
        summary="",
        notes="",
        segment="",
        priority=0,
        pinned=False,
        status=CappedThrottleMappingStatus.PROPOSED,
    )


class CappedThrottleMappingRule(Protocol):
    """A rule a capped throttle mapping must pass. Check returns its problems, or none."""

    def check(self, item: CappedThrottleMapping) -> list[str]: ...


@dataclass
class CappedThrottleMappingSummaryLengthRule:
    max_length: int

    def check(self, item: CappedThrottleMapping) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedThrottleMappingCodePrefixRule:
    prefix: str

    def check(self, item: CappedThrottleMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedThrottleMappingPinnedGuardRule:
    limit: float

    def check(self, item: CappedThrottleMapping) -> list[str]:
        if item.pinned and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CappedThrottleMappingRequiredNotesRule:
    message: str

    def check(self, item: CappedThrottleMapping) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedThrottleMappingValidator:
    """Runs every rule of a capped throttle mapping."""

    rules: list[CappedThrottleMappingRule]

    def validate(self, item: CappedThrottleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedThrottleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedThrottleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_throttle_mapping_validator() -> CappedThrottleMappingValidator:
    return CappedThrottleMappingValidator(
        rules=[CappedThrottleMappingSummaryLengthRule(max_length=86400), CappedThrottleMappingCodePrefixRule(prefix="Q"), CappedThrottleMappingPinnedGuardRule(limit=1.3), CappedThrottleMappingRequiredNotesRule(message="capped throttle mapping needs an entry")],
    )


class CappedThrottleMappingStore(Protocol):
    """Keeps capped throttle mappings by code."""

    def find(self, code: str) -> CappedThrottleMapping | None: ...

    def save(self, item: CappedThrottleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedThrottleMapping]: ...


@dataclass
class MemoryCappedThrottleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedThrottleMapping]
    order: list[str]

    def find(self, code: str) -> CappedThrottleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedThrottleMapping) -> None:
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

    def list(self) -> list[CappedThrottleMapping]:
        out: list[CappedThrottleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_throttle_mapping_store() -> CappedThrottleMappingStore:
    return MemoryCappedThrottleMappingStore(items={}, order=[])


@dataclass
class CachedCappedThrottleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedThrottleMappingStore
    entries: dict[str, CappedThrottleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedThrottleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedThrottleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedThrottleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedThrottleMapping]:
        return self.inner.list()


def new_cached_capped_throttle_mapping_store(
    inner: MemoryCappedThrottleMappingStore,
    ttl: int,
    clock: Clock,
) -> CappedThrottleMappingStore:
    return CachedCappedThrottleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedThrottleMappingQuery:
    """Selects capped throttle mappings. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedThrottleMapping) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedThrottleMapping]) -> list[CappedThrottleMapping]:
        matched: list[CappedThrottleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_throttle_mappings(
    store: CappedThrottleMappingStore,
    query: CappedThrottleMappingQuery,
) -> list[CappedThrottleMapping]:
    return query.apply(store.list())


class CappedThrottleMappingAdjuster(Protocol):
    """One step of the capped throttle mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedThrottleMapping, value: float) -> float: ...


@dataclass
class SegmentCappedThrottleMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: CappedThrottleMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedThrottleMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedThrottleMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedThrottleMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedThrottleMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedThrottleMappingPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CappedThrottleMapping, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class CappedThrottleMappingEngine:
    """Runs the capped throttle mapping steps in order and keeps a trace of each."""

    steps: list[CappedThrottleMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedThrottleMapping) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedThrottleMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_throttle_mapping_engine(flags: Registry) -> CappedThrottleMappingEngine:
    return CappedThrottleMappingEngine(
        steps=[SegmentCappedThrottleMappingAdjuster(factors={"retail": 1.36}), RoundingCappedThrottleMappingAdjuster(step=5.0), FlaggedCappedThrottleMappingAdjuster(flags=flags, flag="capped-throttle-mapping-batched", percent=-2.0), CappedThrottleMappingPriorityOffsetAdjuster(weight=1.07)],
        trace=[],
        floor=3.9,
        ceiling=2621.0,
    )


@dataclass
class CappedThrottleMappingView:
    """How screens and exports show a capped throttle mapping."""

    code: str
    title: str
    threshold_text: str
    summary: str
    notes_text: str
    segment: str
    priority: str
    pinned: str
    status_label: str


def to_capped_throttle_mapping_view(item: CappedThrottleMapping) -> CappedThrottleMappingView:
    return CappedThrottleMappingView(
        code=item.code,
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        summary=truncate(item.summary, 120),
        notes_text=truncate(item.notes, 120),
        segment=item.segment,
        priority=str(item.priority),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_throttle_mapping_views(items: list[CappedThrottleMapping]) -> list[CappedThrottleMappingView]:
    views: list[CappedThrottleMappingView] = []
    for item in items:
        views.append(to_capped_throttle_mapping_view(item))
    return views


def sum_capped_throttle_mapping_view(view: CappedThrottleMappingView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_priority = int(view.priority)
    return parsed_threshold + float(parsed_priority)


@dataclass
class CappedThrottleMappingReport:
    """Totals of capped throttle mappings by segment."""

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


def build_capped_throttle_mapping_report(
    title: str,
    items: list[CappedThrottleMapping],
    clock: Clock,
) -> CappedThrottleMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedThrottleMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedThrottleMappingDesk:
    """Moves capped throttle mappings through their life cycle and keeps a journal of what it did."""

    store: CappedThrottleMappingStore
    validator: CappedThrottleMappingValidator
    clock: Clock
    journal: list[str]
    engine: CappedThrottleMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped throttle mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedThrottleMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped throttle mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedThrottleMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped throttle mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_capped_throttle_mapping_desk(
    store: CappedThrottleMappingStore,
    clock: Clock,
    flags: Registry,
) -> CappedThrottleMappingDesk:
    return CappedThrottleMappingDesk(
        store=store,
        validator=default_capped_throttle_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_throttle_mapping_engine(flags),
    )


def probe_capped_throttle_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-throttle-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_throttle_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
