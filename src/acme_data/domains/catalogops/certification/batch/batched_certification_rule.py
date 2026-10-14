"""Batched certification rules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedCertificationRuleStatus(StrEnum):
    """Where a batched certification rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedCertificationRule:
    """One batched certification rule, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    title: str
    job_id: str
    phone: str
    watermark: int
    approved: bool
    threshold: float
    weight: float
    discount: float
    status: BatchedCertificationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCertificationRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedCertificationRuleStatus) -> bool:
        match self.status:
            case BatchedCertificationRuleStatus.PLANNED:
                return next_ == BatchedCertificationRuleStatus.IN_PROGRESS or next_ == BatchedCertificationRuleStatus.CANCELLED
            case BatchedCertificationRuleStatus.SCHEDULED:
                return next_ == BatchedCertificationRuleStatus.IN_PROGRESS or next_ == BatchedCertificationRuleStatus.CANCELLED
            case BatchedCertificationRuleStatus.IN_PROGRESS:
                return next_ == BatchedCertificationRuleStatus.COMPLETED or next_ == BatchedCertificationRuleStatus.CANCELLED
            case BatchedCertificationRuleStatus.COMPLETED:
                return next_ == BatchedCertificationRuleStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedCertificationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched certification rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(self.rate * self.threshold, 2)

    def copy(self) -> BatchedCertificationRule:
        return BatchedCertificationRule(
            code=self.code,
            name=self.name,
            rate=self.rate,
            title=self.title,
            job_id=self.job_id,
            phone=self.phone,
            watermark=self.watermark,
            approved=self.approved,
            threshold=self.threshold,
            weight=self.weight,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_certification_rule(code: str, name: str) -> BatchedCertificationRule:
    """Starts a batched certification rule in status planned."""
    return BatchedCertificationRule(
        code=code,
        name=name,
        rate=0.0,
        title="",
        job_id="",
        phone="",
        watermark=0,
        approved=False,
        threshold=0.0,
        weight=0.0,
        discount=0.0,
        status=BatchedCertificationRuleStatus.PLANNED,
    )


class BatchedCertificationRuleRule(Protocol):
    """A rule a batched certification rule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCertificationRule) -> list[str]: ...


@dataclass
class BatchedCertificationRuleRequiredNameRule:
    message: str

    def check(self, item: BatchedCertificationRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCertificationRuleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedCertificationRule) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedCertificationRuleRequiredCodeRule:
    message: str

    def check(self, item: BatchedCertificationRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCertificationRuleValidator:
    """Runs every rule of a batched certification rule."""

    rules: list[BatchedCertificationRuleRule]

    def validate(self, item: BatchedCertificationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCertificationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCertificationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_certification_rule_validator() -> BatchedCertificationRuleValidator:
    return BatchedCertificationRuleValidator(
        rules=[BatchedCertificationRuleRequiredNameRule(message="batched certification rule needs this field"), BatchedCertificationRuleThresholdRangeRule(min=5.3, max=4965.3), BatchedCertificationRuleRequiredCodeRule(message="batched certification rule needs a value")],
    )


class BatchedCertificationRuleStore(Protocol):
    """Keeps batched certification rules by code."""

    def find(self, code: str) -> BatchedCertificationRule | None: ...

    def save(self, item: BatchedCertificationRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCertificationRule]: ...


@dataclass
class MemoryBatchedCertificationRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCertificationRule]
    order: list[str]

    def find(self, code: str) -> BatchedCertificationRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCertificationRule) -> None:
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

    def list(self) -> list[BatchedCertificationRule]:
        out: list[BatchedCertificationRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_certification_rule_store() -> BatchedCertificationRuleStore:
    return MemoryBatchedCertificationRuleStore(items={}, order=[])


@dataclass
class CachedBatchedCertificationRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCertificationRuleStore
    entries: dict[str, BatchedCertificationRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCertificationRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCertificationRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCertificationRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCertificationRule]:
        return self.inner.list()


def new_cached_batched_certification_rule_store(
    inner: MemoryBatchedCertificationRuleStore,
    ttl: int,
    clock: Clock,
) -> BatchedCertificationRuleStore:
    return CachedBatchedCertificationRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCertificationRuleQuery:
    """Selects batched certification rules. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCertificationRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCertificationRule]) -> list[BatchedCertificationRule]:
        matched: list[BatchedCertificationRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_certification_rules(
    store: BatchedCertificationRuleStore,
    query: BatchedCertificationRuleQuery,
) -> list[BatchedCertificationRule]:
    return query.apply(store.list())


@dataclass
class BatchedCertificationRuleReport:
    """Totals of batched certification rules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_certification_rule_report(
    title: str,
    items: list[BatchedCertificationRule],
    clock: Clock,
) -> BatchedCertificationRuleReport:
    groups: dict[str, list[BatchedCertificationRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCertificationRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return BatchedCertificationRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedCertificationRuleManager:
    """Moves batched certification rules through their life cycle and keeps a journal of what it did."""

    store: BatchedCertificationRuleStore
    validator: BatchedCertificationRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched certification rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCertificationRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched certification rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCertificationRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_certification_rule_manager(
    store: BatchedCertificationRuleStore,
    clock: Clock,
) -> BatchedCertificationRuleManager:
    return BatchedCertificationRuleManager(
        store=store,
        validator=default_batched_certification_rule_validator(),
        clock=clock,
        journal=[],
    )


def classify_batched_certification_rule(score: float) -> str:
    """Names the band a batched certification rule score falls in."""
    if score < 44.3:
        return "ok"
    if score < 88.6:
        return "high"
    if score < 91.1:
        return "medium"
    return "low"


def normalize_batched_certification_rule_code(code: str) -> str:
    """Puts a batched certification rule code in its canonical BCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCR-"):
        return clean
    return f"BCR-{clean.replace(' ', '-')}"
