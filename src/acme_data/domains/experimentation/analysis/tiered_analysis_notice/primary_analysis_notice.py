"""Primary analysis notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryAnalysisNoticeStatus(StrEnum):
    """Where a primary analysis notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryAnalysisNotice:
    """One primary analysis notice, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    amount: float
    notes: str
    archived: bool
    contact_email: str
    label: str
    floor_value: float
    starts_at: int
    revision: int
    status: PrimaryAnalysisNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAnalysisNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAnalysisNoticeStatus) -> bool:
        match self.status:
            case PrimaryAnalysisNoticeStatus.OPEN:
                return next_ == PrimaryAnalysisNoticeStatus.IN_REVIEW or next_ == PrimaryAnalysisNoticeStatus.REOPENED
            case PrimaryAnalysisNoticeStatus.IN_REVIEW:
                match next_:
                    case PrimaryAnalysisNoticeStatus.RESOLVED:
                        return True
                return False
            case PrimaryAnalysisNoticeStatus.RESOLVED:
                match next_:
                    case PrimaryAnalysisNoticeStatus.ARCHIVED:
                        return True
                return False
            case PrimaryAnalysisNoticeStatus.REOPENED:
                match next_:
                    case PrimaryAnalysisNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryAnalysisNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary analysis notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'primary analysis notice'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) + self.amount, 2)

    def copy(self) -> PrimaryAnalysisNotice:
        return PrimaryAnalysisNotice(
            code=self.code,
            title=self.title,
            channel=self.channel,
            amount=self.amount,
            notes=self.notes,
            archived=self.archived,
            contact_email=self.contact_email,
            label=self.label,
            floor_value=self.floor_value,
            starts_at=self.starts_at,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_analysis_notice(code: str, title: str) -> PrimaryAnalysisNotice:
    """Starts a primary analysis notice in status open."""
    return PrimaryAnalysisNotice(
        code=code,
        title=title,
        channel="",
        amount=0.0,
        notes="",
        archived=False,
        contact_email="",
        label="",
        floor_value=0.0,
        starts_at=0,
        revision=0,
        status=PrimaryAnalysisNoticeStatus.OPEN,
    )


class PrimaryAnalysisNoticeRule(Protocol):
    """A rule a primary analysis notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAnalysisNotice) -> list[str]: ...


@dataclass
class PrimaryAnalysisNoticeNotesLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisNotice) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisNoticeAllowedNotesRule:
    allowed: list[str]

    def check(self, item: PrimaryAnalysisNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is not allowed"]
        return []


@dataclass
class PrimaryAnalysisNoticeTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisNoticeValidator:
    """Runs every rule of a primary analysis notice."""

    rules: list[PrimaryAnalysisNoticeRule]

    def validate(self, item: PrimaryAnalysisNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryAnalysisNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAnalysisNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_analysis_notice_validator() -> PrimaryAnalysisNoticeValidator:
    return PrimaryAnalysisNoticeValidator(
        rules=[PrimaryAnalysisNoticeNotesLengthRule(max_length=80), PrimaryAnalysisNoticeAllowedNotesRule(allowed=[]), PrimaryAnalysisNoticeTitleLengthRule(max_length=80)],
    )


class PrimaryAnalysisNoticeStore(Protocol):
    """Keeps primary analysis notices by code."""

    def find(self, code: str) -> PrimaryAnalysisNotice | None: ...

    def save(self, item: PrimaryAnalysisNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAnalysisNotice]: ...


@dataclass
class MemoryPrimaryAnalysisNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAnalysisNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryAnalysisNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAnalysisNotice) -> None:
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

    def list(self) -> list[PrimaryAnalysisNotice]:
        out: list[PrimaryAnalysisNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_analysis_notice_store() -> PrimaryAnalysisNoticeStore:
    return MemoryPrimaryAnalysisNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryAnalysisNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAnalysisNoticeStore
    entries: dict[str, PrimaryAnalysisNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAnalysisNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAnalysisNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAnalysisNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAnalysisNotice]:
        return self.inner.list()


def new_cached_primary_analysis_notice_store(
    inner: MemoryPrimaryAnalysisNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAnalysisNoticeStore:
    return CachedPrimaryAnalysisNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAnalysisNoticeQuery:
    """Selects primary analysis notices. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAnalysisNotice) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAnalysisNotice]) -> list[PrimaryAnalysisNotice]:
        matched: list[PrimaryAnalysisNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_analysis_notices(
    store: PrimaryAnalysisNoticeStore,
    query: PrimaryAnalysisNoticeQuery,
) -> list[PrimaryAnalysisNotice]:
    return query.apply(store.list())


class PrimaryAnalysisNoticeAdjuster(Protocol):
    """One step of the primary analysis notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAnalysisNotice, value: float) -> float: ...


@dataclass
class RoundingPrimaryAnalysisNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryAnalysisNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryAnalysisNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAnalysisNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryAnalysisNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryAnalysisNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryAnalysisNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryAnalysisNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryAnalysisNoticeEngine:
    """Runs the primary analysis notice steps in order and keeps a trace of each."""

    steps: list[PrimaryAnalysisNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryAnalysisNotice) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAnalysisNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_analysis_notice_engine(flags: Registry) -> PrimaryAnalysisNoticeEngine:
    return PrimaryAnalysisNoticeEngine(
        steps=[RoundingPrimaryAnalysisNoticeAdjuster(step=0.1), MinimumPrimaryAnalysisNoticeAdjuster(minimum=6.8), PercentPrimaryAnalysisNoticeAdjuster(percent=-11.8), FlaggedPrimaryAnalysisNoticeAdjuster(flags=flags, flag="primary-analysis-notice-rolling", percent=-6.5)],
        trace=[],
        floor=0.4,
        ceiling=55648.4,
    )


@dataclass
class PrimaryAnalysisNoticeDesk:
    """Moves primary analysis notices through their life cycle and keeps a journal of what it did."""

    store: PrimaryAnalysisNoticeStore
    validator: PrimaryAnalysisNoticeValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryAnalysisNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary analysis notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAnalysisNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary analysis notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAnalysisNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary analysis notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_analysis_notice_desk(
    store: PrimaryAnalysisNoticeStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryAnalysisNoticeDesk:
    return PrimaryAnalysisNoticeDesk(
        store=store,
        validator=default_primary_analysis_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_analysis_notice_engine(flags),
    )


def merge_primary_analysis_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_analysis_notice(score: float) -> str:
    """Names the band a primary analysis notice score falls in."""
    if score < 50.3:
        return "high"
    if score < 54.2:
        return "minimal"
    if score < 69.3:
        return "ok"
    if score < 80.0:
        return "watch"
    return "elevated"
