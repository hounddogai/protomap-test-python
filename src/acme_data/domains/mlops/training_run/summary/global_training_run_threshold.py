"""Global training run thresholds: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalTrainingRunThresholdStatus(StrEnum):
    """Where a global training run threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalTrainingRunThreshold:
    """A global training run threshold. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    source: str
    watermark: int
    batch_size: int
    tags: list[str]
    ratio: float
    window_days: int
    version: int
    null_ratio: float
    status: GlobalTrainingRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTrainingRunThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalTrainingRunThresholdStatus) -> bool:
        match self.status:
            case GlobalTrainingRunThresholdStatus.DRAFT:
                return next_ == GlobalTrainingRunThresholdStatus.ACTIVE
            case GlobalTrainingRunThresholdStatus.PENDING:
                return next_ == GlobalTrainingRunThresholdStatus.ACTIVE or next_ == GlobalTrainingRunThresholdStatus.SUSPENDED
            case GlobalTrainingRunThresholdStatus.ACTIVE:
                match next_:
                    case GlobalTrainingRunThresholdStatus.SUSPENDED | GlobalTrainingRunThresholdStatus.CLOSED:
                        return True
                return False
            case GlobalTrainingRunThresholdStatus.SUSPENDED:
                match next_:
                    case GlobalTrainingRunThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTrainingRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global training run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'global training run threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.batch_size) * float(self.updated_at), 2)

    def copy(self) -> GlobalTrainingRunThreshold:
        return GlobalTrainingRunThreshold(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            source=self.source,
            watermark=self.watermark,
            batch_size=self.batch_size,
            tags=self.tags,
            ratio=self.ratio,
            window_days=self.window_days,
            version=self.version,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_training_run_threshold(code: str, title: str) -> GlobalTrainingRunThreshold:
    """Starts a global training run threshold in status draft."""
    return GlobalTrainingRunThreshold(
        code=code,
        title=title,
        updated_at=0,
        source="",
        watermark=0,
        batch_size=0,
        tags=[],
        ratio=0.0,
        window_days=0,
        version=0,
        null_ratio=0.0,
        status=GlobalTrainingRunThresholdStatus.DRAFT,
    )


class GlobalTrainingRunThresholdRule(Protocol):
    """A rule a global training run threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]: ...


@dataclass
class GlobalTrainingRunThresholdBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class GlobalTrainingRunThresholdTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalTrainingRunThresholdAllowedSourceRule:
    allowed: list[str]

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class GlobalTrainingRunThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalTrainingRunThresholdCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTrainingRunThresholdWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GlobalTrainingRunThreshold) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalTrainingRunThresholdValidator:
    """Runs every rule of a global training run threshold."""

    rules: list[GlobalTrainingRunThresholdRule]

    def validate(self, item: GlobalTrainingRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTrainingRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTrainingRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_training_run_threshold_validator() -> GlobalTrainingRunThresholdValidator:
    return GlobalTrainingRunThresholdValidator(
        rules=[GlobalTrainingRunThresholdBatchSizeRangeRule(min=255, max=1000), GlobalTrainingRunThresholdTagsLimitRule(max_count=32, banned=["adaptive"]), GlobalTrainingRunThresholdAllowedSourceRule(allowed=["pending", "pending", "pending"]), GlobalTrainingRunThresholdUpdatedAtRangeRule(min=3600, max=3600), GlobalTrainingRunThresholdCodePrefixRule(prefix="ACM"), GlobalTrainingRunThresholdWatermarkRangeRule(min=16, max=120)],
    )


class GlobalTrainingRunThresholdStore(Protocol):
    """Keeps global training run thresholds by code."""

    def find(self, code: str) -> GlobalTrainingRunThreshold | None: ...

    def save(self, item: GlobalTrainingRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTrainingRunThreshold]: ...


@dataclass
class MemoryGlobalTrainingRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTrainingRunThreshold]
    order: list[str]

    def find(self, code: str) -> GlobalTrainingRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTrainingRunThreshold) -> None:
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

    def list(self) -> list[GlobalTrainingRunThreshold]:
        out: list[GlobalTrainingRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_training_run_threshold_store() -> GlobalTrainingRunThresholdStore:
    return MemoryGlobalTrainingRunThresholdStore(items={}, order=[])


@dataclass
class CachedGlobalTrainingRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTrainingRunThresholdStore
    entries: dict[str, GlobalTrainingRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTrainingRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTrainingRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTrainingRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTrainingRunThreshold]:
        return self.inner.list()


def new_cached_global_training_run_threshold_store(
    inner: MemoryGlobalTrainingRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlobalTrainingRunThresholdStore:
    return CachedGlobalTrainingRunThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTrainingRunThresholdQuery:
    """Selects global training run thresholds. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTrainingRunThreshold) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTrainingRunThreshold]) -> list[GlobalTrainingRunThreshold]:
        matched: list[GlobalTrainingRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_training_run_thresholds(
    store: GlobalTrainingRunThresholdStore,
    query: GlobalTrainingRunThresholdQuery,
) -> list[GlobalTrainingRunThreshold]:
    return query.apply(store.list())


@dataclass
class GlobalTrainingRunThresholdReport:
    """Totals of global training run thresholds by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_global_training_run_threshold_report(
    title: str,
    items: list[GlobalTrainingRunThreshold],
    clock: Clock,
) -> GlobalTrainingRunThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalTrainingRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalTrainingRunThresholdManager:
    """Moves global training run thresholds through their life cycle and keeps a journal of what it did."""

    store: GlobalTrainingRunThresholdStore
    validator: GlobalTrainingRunThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTrainingRunThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTrainingRunThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_global_training_run_threshold_manager(
    store: GlobalTrainingRunThresholdStore,
    clock: Clock,
) -> GlobalTrainingRunThresholdManager:
    return GlobalTrainingRunThresholdManager(
        store=store,
        validator=default_global_training_run_threshold_validator(),
        clock=clock,
        journal=[],
    )


def global_training_run_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_global_training_run_threshold(score: float) -> str:
    """Names the band a global training run threshold score falls in."""
    if score < 5.7:
        return "low"
    if score < 58.4:
        return "watch"
    if score < 73.9:
        return "medium"
    if score < 86.6:
        return "high"
    return "minimal"


def global_training_run_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_global_training_run_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
