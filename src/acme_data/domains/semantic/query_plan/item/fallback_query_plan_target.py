"""Fallback query plan targets: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.checkpoint.adaptive_join_path_entry import adaptive_join_path_entry_weight
from acme_data.domains.semantic.join_path.checkpoint.join_path_snapshot import JoinPathSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackQueryPlanTargetStatus(StrEnum):
    """Where a fallback query plan target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackQueryPlanTarget:
    """One fallback query plan target, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    updated_at: int
    checksum: str
    status: FallbackQueryPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryPlanTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryPlanTargetStatus) -> bool:
        match self.status:
            case FallbackQueryPlanTargetStatus.PROPOSED:
                match next_:
                    case FallbackQueryPlanTargetStatus.WITHDRAWN:
                        return True
                return False
            case FallbackQueryPlanTargetStatus.APPROVED:
                return next_ == FallbackQueryPlanTargetStatus.REJECTED
            case FallbackQueryPlanTargetStatus.REJECTED:
                match next_:
                    case FallbackQueryPlanTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.amount + float(self.updated_at), 2)

    def copy(self) -> FallbackQueryPlanTarget:
        return FallbackQueryPlanTarget(
            code=self.code,
            title=self.title,
            amount=self.amount,
            updated_at=self.updated_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_query_plan_target(code: str, title: str) -> FallbackQueryPlanTarget:
    """Starts a fallback query plan target in status proposed."""
    return FallbackQueryPlanTarget(
        code=code,
        title=title,
        amount=0.0,
        updated_at=0,
        checksum="",
        status=FallbackQueryPlanTargetStatus.PROPOSED,
    )


class FallbackQueryPlanTargetRule(Protocol):
    """A rule a fallback query plan target must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryPlanTarget) -> list[str]: ...


@dataclass
class FallbackQueryPlanTargetRequiredTitleRule:
    message: str

    def check(self, item: FallbackQueryPlanTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryPlanTargetChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackQueryPlanTarget) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryPlanTargetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackQueryPlanTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class FallbackQueryPlanTargetCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQueryPlanTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQueryPlanTargetUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackQueryPlanTarget) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryPlanTargetValidator:
    """Runs every rule of a fallback query plan target."""

    rules: list[FallbackQueryPlanTargetRule]

    def validate(self, item: FallbackQueryPlanTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackQueryPlanTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryPlanTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_plan_target_validator() -> FallbackQueryPlanTargetValidator:
    return FallbackQueryPlanTargetValidator(
        rules=[FallbackQueryPlanTargetRequiredTitleRule(message="fallback query plan target needs an entry"), FallbackQueryPlanTargetChecksumLengthRule(max_length=32), FallbackQueryPlanTargetAllowedTitleRule(allowed=["lenient", "batched", "primary"]), FallbackQueryPlanTargetCodePrefixRule(prefix="Q"), FallbackQueryPlanTargetUpdatedAtRangeRule(min=64, max=255)],
    )


class FallbackQueryPlanTargetStore(Protocol):
    """Keeps fallback query plan targets by code."""

    def find(self, code: str) -> FallbackQueryPlanTarget | None: ...

    def save(self, item: FallbackQueryPlanTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryPlanTarget]: ...


@dataclass
class MemoryFallbackQueryPlanTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryPlanTarget]
    order: list[str]

    def find(self, code: str) -> FallbackQueryPlanTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryPlanTarget) -> None:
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

    def list(self) -> list[FallbackQueryPlanTarget]:
        out: list[FallbackQueryPlanTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_plan_target_store() -> FallbackQueryPlanTargetStore:
    return MemoryFallbackQueryPlanTargetStore(items={}, order=[])


@dataclass
class CachedFallbackQueryPlanTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryPlanTargetStore
    entries: dict[str, FallbackQueryPlanTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryPlanTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryPlanTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryPlanTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryPlanTarget]:
        return self.inner.list()


def new_cached_fallback_query_plan_target_store(
    inner: MemoryFallbackQueryPlanTargetStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryPlanTargetStore:
    return CachedFallbackQueryPlanTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryPlanTargetQuery:
    """Selects fallback query plan targets. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryPlanTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryPlanTarget]) -> list[FallbackQueryPlanTarget]:
        matched: list[FallbackQueryPlanTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_plan_targets(
    store: FallbackQueryPlanTargetStore,
    query: FallbackQueryPlanTargetQuery,
) -> list[FallbackQueryPlanTarget]:
    return query.apply(store.list())


@dataclass
class FallbackQueryPlanTargetView:
    """How screens and exports show a fallback query plan target."""

    code_text: str
    title: str
    amount_text: str
    updated_at: str
    checksum: str
    status_label: str


def to_fallback_query_plan_target_view(item: FallbackQueryPlanTarget) -> FallbackQueryPlanTargetView:
    return FallbackQueryPlanTargetView(
        code_text=item.code,
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        updated_at=str(item.updated_at),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_plan_target_views(items: list[FallbackQueryPlanTarget]) -> list[FallbackQueryPlanTargetView]:
    views: list[FallbackQueryPlanTargetView] = []
    for item in items:
        views.append(to_fallback_query_plan_target_view(item))
    return views


def sum_fallback_query_plan_target_view(view: FallbackQueryPlanTargetView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_amount + float(parsed_updated_at)


@dataclass
class FallbackQueryPlanTargetReport:
    """Totals of fallback query plan targets by title."""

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


def build_fallback_query_plan_target_report(
    title: str,
    items: list[FallbackQueryPlanTarget],
    clock: Clock,
) -> FallbackQueryPlanTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackQueryPlanTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackQueryPlanTargetCoordinator:
    """Moves fallback query plan targets through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryPlanTargetStore
    validator: FallbackQueryPlanTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query plan target {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryPlanTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query plan target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryPlanTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_query_plan_target_coordinator(
    store: FallbackQueryPlanTargetStore,
    clock: Clock,
) -> FallbackQueryPlanTargetCoordinator:
    return FallbackQueryPlanTargetCoordinator(
        store=store,
        validator=default_fallback_query_plan_target_validator(),
        clock=clock,
        journal=[],
    )


def fallback_query_plan_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def fallback_query_plan_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_join_path_snapshots_for_target(items: list[JoinPathSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_fallback_query_plan_targets_from_snapshot(
    items: list[JoinPathSnapshot],
) -> list[FallbackQueryPlanTarget]:
    out: list[FallbackQueryPlanTarget] = []
    for item in items:
        derived = new_fallback_query_plan_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_fallback_query_plan_target(item: FallbackQueryPlanTarget) -> float:
    return adaptive_join_path_entry_weight(5, True)
