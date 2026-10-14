"""Cursor digests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.snapshot.connector_snapshot import connector_snapshot_weight
from acme_data.domains.ingestion.connector.snapshot.pending_connector_snapshot import PendingConnectorSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CursorDigestStatus(StrEnum):
    """Where a cursor digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CursorDigest:
    """The record of a cursor digest and its current status."""

    code: str
    title: str
    created_at: int
    margin: float
    batch_size: int
    score: float
    reviewer: str
    tags: list[str]
    status: CursorDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CursorDigestStatus) -> bool:
        match self.status:
            case CursorDigestStatus.NEW:
                return next_ == CursorDigestStatus.QUEUED
            case CursorDigestStatus.QUEUED:
                return next_ == CursorDigestStatus.DONE
            case CursorDigestStatus.RUNNING:
                match next_:
                    case CursorDigestStatus.DONE | CursorDigestStatus.FAILED:
                        return True
                return False
            case CursorDigestStatus.DONE:
                match next_:
                    case CursorDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'cursor digest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.created_at) * float(self.batch_size), 2)

    def copy(self) -> CursorDigest:
        return CursorDigest(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            margin=self.margin,
            batch_size=self.batch_size,
            score=self.score,
            reviewer=self.reviewer,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_digest(code: str, title: str) -> CursorDigest:
    """Starts a cursor digest in status new."""
    return CursorDigest(
        code=code,
        title=title,
        created_at=0,
        margin=0.0,
        batch_size=0,
        score=0.0,
        reviewer="",
        tags=[],
        status=CursorDigestStatus.NEW,
    )


class CursorDigestRule(Protocol):
    """A rule a cursor digest must pass. Check returns its problems, or none."""

    def check(self, item: CursorDigest) -> list[str]: ...


@dataclass
class CursorDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CursorDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class CursorDigestMarginRangeRule:
    min: float
    max: float

    def check(self, item: CursorDigest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class CursorDigestReviewerLengthRule:
    max_length: int

    def check(self, item: CursorDigest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorDigestValidator:
    """Runs every rule of a cursor digest."""

    rules: list[CursorDigestRule]

    def validate(self, item: CursorDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_digest_validator() -> CursorDigestValidator:
    return CursorDigestValidator(
        rules=[CursorDigestAllowedCodeRule(allowed=["capped"]), CursorDigestMarginRangeRule(min=5.4, max=1638.8), CursorDigestReviewerLengthRule(max_length=120)],
    )


class CursorDigestStore(Protocol):
    """Keeps cursor digests by code."""

    def find(self, code: str) -> CursorDigest | None: ...

    def save(self, item: CursorDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorDigest]: ...


@dataclass
class MemoryCursorDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorDigest]
    order: list[str]

    def find(self, code: str) -> CursorDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorDigest) -> None:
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

    def list(self) -> list[CursorDigest]:
        out: list[CursorDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_digest_store() -> CursorDigestStore:
    return MemoryCursorDigestStore(items={}, order=[])


@dataclass
class CachedCursorDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorDigestStore
    entries: dict[str, CursorDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorDigest]:
        return self.inner.list()


def new_cached_cursor_digest_store(inner: MemoryCursorDigestStore, ttl: int, clock: Clock) -> CursorDigestStore:
    return CachedCursorDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorDigestQuery:
    """Selects cursor digests. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorDigest]) -> list[CursorDigest]:
        matched: list[CursorDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_digests(store: CursorDigestStore, query: CursorDigestQuery) -> list[CursorDigest]:
    return query.apply(store.list())


class CursorDigestAdjuster(Protocol):
    """One step of the cursor digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorDigest, value: float) -> float: ...


@dataclass
class TitleCursorDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CursorDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCursorDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCursorDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCursorDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCursorDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCursorDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorDigestEngine:
    """Runs the cursor digest steps in order and keeps a trace of each."""

    steps: list[CursorDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CursorDigest) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cursor_digest_engine(flags: Registry) -> CursorDigestEngine:
    return CursorDigestEngine(
        steps=[TitleCursorDigestAdjuster(factors={"online": 1.27, "retail": 0.95}), TieredCursorDigestAdjuster(bounds=[628.0, 3750.0, 6490.0, 9306.0], rates=[1.1, 0.85, 1.16, 0.88]), FlaggedCursorDigestAdjuster(flags=flags, flag="cursor-digest-tiered", percent=-10.0), CapCursorDigestAdjuster(cap=32827.0), RoundingCursorDigestAdjuster(step=0.05), PercentCursorDigestAdjuster(percent=-15.3)],
        trace=[],
        floor=4.9,
        ceiling=72647.3,
    )


@dataclass
class CursorDigestView:
    """How screens and exports show a cursor digest."""

    code: str
    title_text: str
    created_at: str
    margin: str
    batch_size: str
    score_text: str
    reviewer: str
    status_label: str


def to_cursor_digest_view(item: CursorDigest) -> CursorDigestView:
    return CursorDigestView(
        code=truncate(item.code, 64),
        title_text=item.title,
        created_at=str(item.created_at),
        margin=format(item.margin, ".2f"),
        batch_size=str(item.batch_size),
        score_text=format(item.score, ".2f"),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_digest_views(items: list[CursorDigest]) -> list[CursorDigestView]:
    views: list[CursorDigestView] = []
    for item in items:
        views.append(to_cursor_digest_view(item))
    return views


def sum_cursor_digest_view(view: CursorDigestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_margin = float(view.margin)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_created_at) + parsed_margin + float(parsed_batch_size)


@dataclass
class CursorDigestWorkflow:
    """Moves cursor digests through their life cycle and keeps a journal of what it did."""

    store: CursorDigestStore
    validator: CursorDigestValidator
    clock: Clock
    journal: list[str]
    engine: CursorDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor digest {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cursor_digest_workflow(store: CursorDigestStore, clock: Clock, flags: Registry) -> CursorDigestWorkflow:
    return CursorDigestWorkflow(
        store=store,
        validator=default_cursor_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_digest_engine(flags),
    )


def classify_cursor_digest(score: float) -> str:
    """Names the band a cursor digest score falls in."""
    if score < 54.2:
        return "medium"
    if score < 67.3:
        return "minimal"
    return "elevated"


def probe_cursor_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def cursor_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_connector_snapshots_for_digest(items: list[PendingConnectorSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_cursor_digests_from_snapshot(items: list[PendingConnectorSnapshot]) -> list[CursorDigest]:
    out: list[CursorDigest] = []
    for item in items:
        derived = new_cursor_digest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_cursor_digest(item: CursorDigest) -> float:
    return connector_snapshot_weight(1, True)
