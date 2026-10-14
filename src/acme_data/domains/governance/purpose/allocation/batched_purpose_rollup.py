"""Batched purpose rollups: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.tier.default_consent_draft import DefaultConsentDraft
from acme_data.domains.governance.consent.tier.regional_consent_variance import regional_consent_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedPurposeRollupStatus(StrEnum):
    """Where a batched purpose rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedPurposeRollup:
    """One batched purpose rollup, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    starts_at: int
    ceiling: float
    job_id: str
    quantity: int
    retries: int
    status: BatchedPurposeRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPurposeRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPurposeRollupStatus) -> bool:
        match self.status:
            case BatchedPurposeRollupStatus.REQUESTED:
                return next_ == BatchedPurposeRollupStatus.GRANTED or next_ == BatchedPurposeRollupStatus.REVOKED
            case BatchedPurposeRollupStatus.GRANTED:
                match next_:
                    case BatchedPurposeRollupStatus.REVOKED:
                        return True
                return False
            case BatchedPurposeRollupStatus.REVOKED:
                return next_ == BatchedPurposeRollupStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedPurposeRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched purpose rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.freshness_hours) * float(self.quantity), 2)

    def copy(self) -> BatchedPurposeRollup:
        return BatchedPurposeRollup(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            ceiling=self.ceiling,
            job_id=self.job_id,
            quantity=self.quantity,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_purpose_rollup(code: str, title: str) -> BatchedPurposeRollup:
    """Starts a batched purpose rollup in status requested."""
    return BatchedPurposeRollup(
        code=code,
        title=title,
        freshness_hours=0,
        starts_at=0,
        ceiling=0.0,
        job_id="",
        quantity=0,
        retries=0,
        status=BatchedPurposeRollupStatus.REQUESTED,
    )


class BatchedPurposeRollupRule(Protocol):
    """A rule a batched purpose rollup must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPurposeRollup) -> list[str]: ...


@dataclass
class BatchedPurposeRollupJobIdLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeRollup) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeRollupFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedPurposeRollup) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedPurposeRollupTitleLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeRollupValidator:
    """Runs every rule of a batched purpose rollup."""

    rules: list[BatchedPurposeRollupRule]

    def validate(self, item: BatchedPurposeRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedPurposeRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPurposeRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_purpose_rollup_validator() -> BatchedPurposeRollupValidator:
    return BatchedPurposeRollupValidator(
        rules=[BatchedPurposeRollupJobIdLengthRule(max_length=120), BatchedPurposeRollupFreshnessHoursRangeRule(min=3600, max=86400), BatchedPurposeRollupTitleLengthRule(max_length=86400)],
    )


class BatchedPurposeRollupStore(Protocol):
    """Keeps batched purpose rollups by code."""

    def find(self, code: str) -> BatchedPurposeRollup | None: ...

    def save(self, item: BatchedPurposeRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPurposeRollup]: ...


@dataclass
class MemoryBatchedPurposeRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPurposeRollup]
    order: list[str]

    def find(self, code: str) -> BatchedPurposeRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPurposeRollup) -> None:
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

    def list(self) -> list[BatchedPurposeRollup]:
        out: list[BatchedPurposeRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_purpose_rollup_store() -> BatchedPurposeRollupStore:
    return MemoryBatchedPurposeRollupStore(items={}, order=[])


@dataclass
class CachedBatchedPurposeRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPurposeRollupStore
    entries: dict[str, BatchedPurposeRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPurposeRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPurposeRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPurposeRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPurposeRollup]:
        return self.inner.list()


def new_cached_batched_purpose_rollup_store(
    inner: MemoryBatchedPurposeRollupStore,
    ttl: int,
    clock: Clock,
) -> BatchedPurposeRollupStore:
    return CachedBatchedPurposeRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPurposeRollupQuery:
    """Selects batched purpose rollups. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPurposeRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPurposeRollup]) -> list[BatchedPurposeRollup]:
        matched: list[BatchedPurposeRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_purpose_rollups(
    store: BatchedPurposeRollupStore,
    query: BatchedPurposeRollupQuery,
) -> list[BatchedPurposeRollup]:
    return query.apply(store.list())


@dataclass
class BatchedPurposeRollupView:
    """How screens and exports show a batched purpose rollup."""

    code_text: str
    title: str
    freshness_hours: str
    starts_at_text: str
    ceiling_text: str
    job_id: str
    quantity_text: str
    retries: str
    status_label: str


def to_batched_purpose_rollup_view(item: BatchedPurposeRollup) -> BatchedPurposeRollupView:
    return BatchedPurposeRollupView(
        code_text=truncate(item.code, 40),
        title=truncate(item.title, 64),
        freshness_hours=str(item.freshness_hours),
        starts_at_text=str(item.starts_at),
        ceiling_text=format(item.ceiling, ".2f"),
        job_id=item.job_id,
        quantity_text=str(item.quantity),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_batched_purpose_rollup_views(items: list[BatchedPurposeRollup]) -> list[BatchedPurposeRollupView]:
    views: list[BatchedPurposeRollupView] = []
    for item in items:
        views.append(to_batched_purpose_rollup_view(item))
    return views


def sum_batched_purpose_rollup_view(view: BatchedPurposeRollupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_freshness_hours) + float(parsed_starts_at) + parsed_ceiling


@dataclass
class BatchedPurposeRollupReport:
    """Totals of batched purpose rollups by title."""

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


def build_batched_purpose_rollup_report(
    title: str,
    items: list[BatchedPurposeRollup],
    clock: Clock,
) -> BatchedPurposeRollupReport:
    groups: dict[str, list[BatchedPurposeRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedPurposeRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BatchedPurposeRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedPurposeRollupManager:
    """Moves batched purpose rollups through their life cycle and keeps a journal of what it did."""

    store: BatchedPurposeRollupStore
    validator: BatchedPurposeRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPurposeRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPurposeRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_batched_purpose_rollup_manager(
    store: BatchedPurposeRollupStore,
    clock: Clock,
) -> BatchedPurposeRollupManager:
    return BatchedPurposeRollupManager(
        store=store,
        validator=default_batched_purpose_rollup_validator(),
        clock=clock,
        journal=[],
    )


def probe_batched_purpose_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-purpose-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_purpose_rollup(score: float) -> str:
    """Names the band a batched purpose rollup score falls in."""
    if score < 16.8:
        return "high"
    if score < 38.6:
        return "critical"
    if score < 40.0:
        return "elevated"
    return "minimal"


def merge_batched_purpose_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_consent_drafts_for_rollup(items: list[DefaultConsentDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_batched_purpose_rollups_from_draft(items: list[DefaultConsentDraft]) -> list[BatchedPurposeRollup]:
    out: list[BatchedPurposeRollup] = []
    for item in items:
        derived = new_batched_purpose_rollup(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_batched_purpose_rollup(item: BatchedPurposeRollup) -> float:
    return regional_consent_variance_weight(1, True)
