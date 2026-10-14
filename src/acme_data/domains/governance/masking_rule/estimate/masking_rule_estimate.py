"""Masking rule estimates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class MaskingRuleEstimateStatus(StrEnum):
    """Where a masking rule estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleEstimate:
    """A masking rule estimate. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    retries: int
    approved: bool
    attempts: int
    feature_name: str
    currency: str
    channel: str
    partition: str
    status: MaskingRuleEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleEstimateStatus) -> bool:
        match self.status:
            case MaskingRuleEstimateStatus.NEW:
                return next_ == MaskingRuleEstimateStatus.QUEUED or next_ == MaskingRuleEstimateStatus.FAILED
            case MaskingRuleEstimateStatus.QUEUED:
                return next_ == MaskingRuleEstimateStatus.FAILED
            case MaskingRuleEstimateStatus.RUNNING:
                return next_ == MaskingRuleEstimateStatus.DONE or next_ == MaskingRuleEstimateStatus.FAILED
            case MaskingRuleEstimateStatus.DONE:
                return next_ == MaskingRuleEstimateStatus.FAILED
        return False

    def move_to(self, next_: MaskingRuleEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(float(self.window_days) + float(self.attempts), 2)

    def copy(self) -> MaskingRuleEstimate:
        return MaskingRuleEstimate(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            retries=self.retries,
            approved=self.approved,
            attempts=self.attempts,
            feature_name=self.feature_name,
            currency=self.currency,
            channel=self.channel,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_masking_rule_estimate(code: str, name: str) -> MaskingRuleEstimate:
    """Starts a masking rule estimate in status new."""
    return MaskingRuleEstimate(
        code=code,
        name=name,
        window_days=0,
        retries=0,
        approved=False,
        attempts=0,
        feature_name="",
        currency="",
        channel="",
        partition="",
        status=MaskingRuleEstimateStatus.NEW,
    )


class MaskingRuleEstimateRule(Protocol):
    """A rule a masking rule estimate must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleEstimate) -> list[str]: ...


@dataclass
class MaskingRuleEstimateWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleEstimate) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleEstimateAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: MaskingRuleEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is missing"]
        return []


@dataclass
class MaskingRuleEstimateFeatureNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleEstimate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleEstimateValidator:
    """Runs every rule of a masking rule estimate."""

    rules: list[MaskingRuleEstimateRule]

    def validate(self, item: MaskingRuleEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_estimate_validator() -> MaskingRuleEstimateValidator:
    return MaskingRuleEstimateValidator(
        rules=[MaskingRuleEstimateWindowDaysRangeRule(min=120, max=3600), MaskingRuleEstimateAllowedPartitionRule(allowed=[]), MaskingRuleEstimateFeatureNameLengthRule(max_length=3600)],
    )


class MaskingRuleEstimateStore(Protocol):
    """Keeps masking rule estimates by code."""

    def find(self, code: str) -> MaskingRuleEstimate | None: ...

    def save(self, item: MaskingRuleEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleEstimate]: ...


@dataclass
class MemoryMaskingRuleEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleEstimate]
    order: list[str]

    def find(self, code: str) -> MaskingRuleEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleEstimate) -> None:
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

    def list(self) -> list[MaskingRuleEstimate]:
        out: list[MaskingRuleEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_estimate_store() -> MaskingRuleEstimateStore:
    return MemoryMaskingRuleEstimateStore(items={}, order=[])


@dataclass
class CachedMaskingRuleEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleEstimateStore
    entries: dict[str, MaskingRuleEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleEstimate]:
        return self.inner.list()


def new_cached_masking_rule_estimate_store(
    inner: MemoryMaskingRuleEstimateStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleEstimateStore:
    return CachedMaskingRuleEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleEstimateQuery:
    """Selects masking rule estimates. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleEstimate]) -> list[MaskingRuleEstimate]:
        matched: list[MaskingRuleEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_estimates(
    store: MaskingRuleEstimateStore,
    query: MaskingRuleEstimateQuery,
) -> list[MaskingRuleEstimate]:
    return query.apply(store.list())


@dataclass
class MaskingRuleEstimateManager:
    """Moves masking rule estimates through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleEstimateStore
    validator: MaskingRuleEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_masking_rule_estimate_manager(store: MaskingRuleEstimateStore, clock: Clock) -> MaskingRuleEstimateManager:
    return MaskingRuleEstimateManager(
        store=store,
        validator=default_masking_rule_estimate_validator(),
        clock=clock,
        journal=[],
    )


def normalize_masking_rule_estimate_code(code: str) -> str:
    """Puts a masking rule estimate code in its canonical MRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRE-"):
        return clean
    return f"MRE-{clean.replace(' ', '-')}"


def merge_masking_rule_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def masking_rule_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12865.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12865.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_masking_rule_estimate(score: float) -> str:
    """Names the band a masking rule estimate score falls in."""
    if score < 23.5:
        return "ok"
    if score < 40.5:
        return "medium"
    if score < 47.6:
        return "high"
    if score < 67.5:
        return "minimal"
    return "critical"
