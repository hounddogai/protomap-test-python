"""Batched idle cluster digests: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedIdleClusterDigestStatus(StrEnum):
    """Where a batched idle cluster digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedIdleClusterDigest:
    """A batched idle cluster digest. Its code is unique within a tenant."""

    code: str
    label: str
    revision: int
    threshold: float
    locale: str
    limit: int
    contact_email: str
    notes: str
    feature_name: str
    archived: bool
    status: BatchedIdleClusterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedIdleClusterDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedIdleClusterDigestStatus) -> bool:
        match self.status:
            case BatchedIdleClusterDigestStatus.PROPOSED:
                return next_ == BatchedIdleClusterDigestStatus.REJECTED
            case BatchedIdleClusterDigestStatus.APPROVED:
                return next_ == BatchedIdleClusterDigestStatus.REJECTED or next_ == BatchedIdleClusterDigestStatus.WITHDRAWN
            case BatchedIdleClusterDigestStatus.REJECTED:
                match next_:
                    case BatchedIdleClusterDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedIdleClusterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched idle cluster digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.limit) - float(self.revision), 2)

    def copy(self) -> BatchedIdleClusterDigest:
        return BatchedIdleClusterDigest(
            code=self.code,
            label=self.label,
            revision=self.revision,
            threshold=self.threshold,
            locale=self.locale,
            limit=self.limit,
            contact_email=self.contact_email,
            notes=self.notes,
            feature_name=self.feature_name,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_idle_cluster_digest(code: str, label: str) -> BatchedIdleClusterDigest:
    """Starts a batched idle cluster digest in status proposed."""
    return BatchedIdleClusterDigest(
        code=code,
        label=label,
        revision=0,
        threshold=0.0,
        locale="",
        limit=0,
        contact_email="",
        notes="",
        feature_name="",
        archived=False,
        status=BatchedIdleClusterDigestStatus.PROPOSED,
    )


class BatchedIdleClusterDigestRule(Protocol):
    """A rule a batched idle cluster digest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedIdleClusterDigest) -> list[str]: ...


@dataclass
class BatchedIdleClusterDigestRequiredContactEmailRule:
    message: str

    def check(self, item: BatchedIdleClusterDigest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterDigestRequiredLocaleRule:
    message: str

    def check(self, item: BatchedIdleClusterDigest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterDigestRequiredCodeRule:
    message: str

    def check(self, item: BatchedIdleClusterDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterDigestLocaleLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterDigest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterDigestLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedIdleClusterDigest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedIdleClusterDigestArchivedGuardRule:
    limit: int

    def check(self, item: BatchedIdleClusterDigest) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class BatchedIdleClusterDigestValidator:
    """Runs every rule of a batched idle cluster digest."""

    rules: list[BatchedIdleClusterDigestRule]

    def validate(self, item: BatchedIdleClusterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedIdleClusterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedIdleClusterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_idle_cluster_digest_validator() -> BatchedIdleClusterDigestValidator:
    return BatchedIdleClusterDigestValidator(
        rules=[BatchedIdleClusterDigestRequiredContactEmailRule(message="batched idle cluster digest needs a value"), BatchedIdleClusterDigestRequiredLocaleRule(message="batched idle cluster digest needs a value"), BatchedIdleClusterDigestRequiredCodeRule(message="batched idle cluster digest needs an entry"), BatchedIdleClusterDigestLocaleLengthRule(max_length=1000), BatchedIdleClusterDigestLimitRangeRule(min=64, max=64), BatchedIdleClusterDigestArchivedGuardRule(limit=1000)],
    )


class BatchedIdleClusterDigestStore(Protocol):
    """Keeps batched idle cluster digests by code."""

    def find(self, code: str) -> BatchedIdleClusterDigest | None: ...

    def save(self, item: BatchedIdleClusterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedIdleClusterDigest]: ...


@dataclass
class MemoryBatchedIdleClusterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedIdleClusterDigest]
    order: list[str]

    def find(self, code: str) -> BatchedIdleClusterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedIdleClusterDigest) -> None:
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

    def list(self) -> list[BatchedIdleClusterDigest]:
        out: list[BatchedIdleClusterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_idle_cluster_digest_store() -> BatchedIdleClusterDigestStore:
    return MemoryBatchedIdleClusterDigestStore(items={}, order=[])


@dataclass
class CachedBatchedIdleClusterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedIdleClusterDigestStore
    entries: dict[str, BatchedIdleClusterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedIdleClusterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedIdleClusterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedIdleClusterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedIdleClusterDigest]:
        return self.inner.list()


def new_cached_batched_idle_cluster_digest_store(
    inner: MemoryBatchedIdleClusterDigestStore,
    ttl: int,
    clock: Clock,
) -> BatchedIdleClusterDigestStore:
    return CachedBatchedIdleClusterDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedIdleClusterDigestQuery:
    """Selects batched idle cluster digests. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedIdleClusterDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedIdleClusterDigest]) -> list[BatchedIdleClusterDigest]:
        matched: list[BatchedIdleClusterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_idle_cluster_digests(
    store: BatchedIdleClusterDigestStore,
    query: BatchedIdleClusterDigestQuery,
) -> list[BatchedIdleClusterDigest]:
    return query.apply(store.list())


class BatchedIdleClusterDigestStep(Protocol):
    """One step of the batched idle cluster digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedIdleClusterDigest, value: float) -> float: ...


@dataclass
class RoundingBatchedIdleClusterDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedIdleClusterDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleBatchedIdleClusterDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: BatchedIdleClusterDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedIdleClusterDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedIdleClusterDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedIdleClusterDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedIdleClusterDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedIdleClusterDigestEngine:
    """Runs the batched idle cluster digest steps in order and keeps a trace of each."""

    steps: list[BatchedIdleClusterDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedIdleClusterDigest) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedIdleClusterDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_idle_cluster_digest_engine(flags: Registry) -> BatchedIdleClusterDigestEngine:
    return BatchedIdleClusterDigestEngine(
        steps=[RoundingBatchedIdleClusterDigestAdjuster(step=5.0), LocaleBatchedIdleClusterDigestAdjuster(factors={"east": 1.14, "central": 0.76, "online": 0.83}), CapBatchedIdleClusterDigestAdjuster(cap=48504.0), FlaggedBatchedIdleClusterDigestAdjuster(flags=flags, flag="batched-idle-cluster-digest-legacy", percent=5.0)],
        trace=[],
        floor=2.8,
        ceiling=3038.1,
    )


@dataclass
class BatchedIdleClusterDigestView:
    """How screens and exports show a batched idle cluster digest."""

    code_text: str
    label_text: str
    revision: str
    threshold: str
    locale_text: str
    limit: str
    contact_email: str
    notes: str
    feature_name_text: str
    archived: str
    status_label: str


def to_batched_idle_cluster_digest_view(item: BatchedIdleClusterDigest) -> BatchedIdleClusterDigestView:
    return BatchedIdleClusterDigestView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        revision=str(item.revision),
        threshold=format(item.threshold, ".2f"),
        locale_text=truncate(item.locale, 40),
        limit=str(item.limit),
        contact_email=truncate(item.contact_email, 64),
        notes=truncate(item.notes, 120),
        feature_name_text=item.feature_name,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_idle_cluster_digest_views(
    items: list[BatchedIdleClusterDigest],
) -> list[BatchedIdleClusterDigestView]:
    views: list[BatchedIdleClusterDigestView] = []
    for item in items:
        views.append(to_batched_idle_cluster_digest_view(item))
    return views


def sum_batched_idle_cluster_digest_view(view: BatchedIdleClusterDigestView) -> float:
    parsed_revision = int(view.revision)
    parsed_threshold = float(view.threshold)
    parsed_limit = int(view.limit)
    return float(parsed_revision) + parsed_threshold + float(parsed_limit)


@dataclass
class BatchedIdleClusterDigestReport:
    """Totals of batched idle cluster digests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_batched_idle_cluster_digest_report(
    title: str,
    items: list[BatchedIdleClusterDigest],
    clock: Clock,
) -> BatchedIdleClusterDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedIdleClusterDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_idle_cluster_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_idle_cluster_digest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_batched_idle_cluster_digest_code(code: str) -> str:
    """Puts a batched idle cluster digest code in its canonical BICD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BICD-"):
        return clean
    return f"BICD-{clean.replace(' ', '-')}"
