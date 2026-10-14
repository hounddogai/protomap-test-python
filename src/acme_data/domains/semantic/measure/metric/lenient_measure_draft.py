"""Lenient measure drafts: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.view_segment.batched_view_estimate import normalize_batched_view_estimate_code
from acme_data.domains.semantic.view.view_segment.weighted_view_target import WeightedViewTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientMeasureDraftStatus(StrEnum):
    """Where a lenient measure draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientMeasureDraft:
    """A lenient measure draft. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    margin: float
    unit: str
    status: LenientMeasureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasureDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientMeasureDraftStatus) -> bool:
        match self.status:
            case LenientMeasureDraftStatus.DRAFT:
                match next_:
                    case LenientMeasureDraftStatus.SUSPENDED:
                        return True
                return False
            case LenientMeasureDraftStatus.PENDING:
                return next_ == LenientMeasureDraftStatus.SUSPENDED or next_ == LenientMeasureDraftStatus.CLOSED
            case LenientMeasureDraftStatus.ACTIVE:
                return next_ == LenientMeasureDraftStatus.SUSPENDED
            case LenientMeasureDraftStatus.SUSPENDED:
                match next_:
                    case LenientMeasureDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMeasureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient measure draft'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.discount - self.margin, 2)

    def copy(self) -> LenientMeasureDraft:
        return LenientMeasureDraft(
            code=self.code,
            title=self.title,
            discount=self.discount,
            margin=self.margin,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_measure_draft(code: str, title: str) -> LenientMeasureDraft:
    """Starts a lenient measure draft in status draft."""
    return LenientMeasureDraft(
        code=code,
        title=title,
        discount=0.0,
        margin=0.0,
        unit="",
        status=LenientMeasureDraftStatus.DRAFT,
    )


class LenientMeasureDraftRule(Protocol):
    """A rule a lenient measure draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientMeasureDraft) -> list[str]: ...


@dataclass
class LenientMeasureDraftCodePrefixRule:
    prefix: str

    def check(self, item: LenientMeasureDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMeasureDraftTitleLengthRule:
    max_length: int

    def check(self, item: LenientMeasureDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientMeasureDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class LenientMeasureDraftRequiredCodeRule:
    message: str

    def check(self, item: LenientMeasureDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureDraftRequiredUnitRule:
    message: str

    def check(self, item: LenientMeasureDraft) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureDraftValidator:
    """Runs every rule of a lenient measure draft."""

    rules: list[LenientMeasureDraftRule]

    def validate(self, item: LenientMeasureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMeasureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMeasureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_measure_draft_validator() -> LenientMeasureDraftValidator:
    return LenientMeasureDraftValidator(
        rules=[LenientMeasureDraftCodePrefixRule(prefix="OPS"), LenientMeasureDraftTitleLengthRule(max_length=255), LenientMeasureDraftAllowedTitleRule(allowed=[]), LenientMeasureDraftRequiredCodeRule(message="lenient measure draft needs a value"), LenientMeasureDraftRequiredUnitRule(message="lenient measure draft needs a value")],
    )


class LenientMeasureDraftStore(Protocol):
    """Keeps lenient measure drafts by code."""

    def find(self, code: str) -> LenientMeasureDraft | None: ...

    def save(self, item: LenientMeasureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMeasureDraft]: ...


@dataclass
class MemoryLenientMeasureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMeasureDraft]
    order: list[str]

    def find(self, code: str) -> LenientMeasureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMeasureDraft) -> None:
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

    def list(self) -> list[LenientMeasureDraft]:
        out: list[LenientMeasureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_measure_draft_store() -> LenientMeasureDraftStore:
    return MemoryLenientMeasureDraftStore(items={}, order=[])


@dataclass
class CachedLenientMeasureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMeasureDraftStore
    entries: dict[str, LenientMeasureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMeasureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMeasureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMeasureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMeasureDraft]:
        return self.inner.list()


def new_cached_lenient_measure_draft_store(
    inner: MemoryLenientMeasureDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientMeasureDraftStore:
    return CachedLenientMeasureDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMeasureDraftQuery:
    """Selects lenient measure drafts. Empty fields match all."""

    unit: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMeasureDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMeasureDraft]) -> list[LenientMeasureDraft]:
        matched: list[LenientMeasureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_measure_drafts(
    store: LenientMeasureDraftStore,
    query: LenientMeasureDraftQuery,
) -> list[LenientMeasureDraft]:
    return query.apply(store.list())


@dataclass
class LenientMeasureDraftReport:
    """Totals of lenient measure drafts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_lenient_measure_draft_report(
    title: str,
    items: list[LenientMeasureDraft],
    clock: Clock,
) -> LenientMeasureDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientMeasureDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientMeasureDraftCoordinator:
    """Moves lenient measure drafts through their life cycle and keeps a journal of what it did."""

    store: LenientMeasureDraftStore
    validator: LenientMeasureDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient measure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMeasureDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient measure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMeasureDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_lenient_measure_draft_coordinator(
    store: LenientMeasureDraftStore,
    clock: Clock,
) -> LenientMeasureDraftCoordinator:
    return LenientMeasureDraftCoordinator(
        store=store,
        validator=default_lenient_measure_draft_validator(),
        clock=clock,
        journal=[],
    )


def lenient_measure_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_lenient_measure_draft(score: float) -> str:
    """Names the band a lenient measure draft score falls in."""
    if score < 48.3:
        return "watch"
    if score < 73.0:
        return "minimal"
    return "critical"


def probe_lenient_measure_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-measure-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_measure_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_view_targets_for_draft(items: list[WeightedViewTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_lenient_measure_drafts_from_target(items: list[WeightedViewTarget]) -> list[LenientMeasureDraft]:
    out: list[LenientMeasureDraft] = []
    for item in items:
        derived = new_lenient_measure_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_lenient_measure_draft(item: LenientMeasureDraft) -> str:
    return normalize_batched_view_estimate_code(item.code)
