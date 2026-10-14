"""Legacy masking rule records: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyMaskingRuleRecordStatus(StrEnum):
    """Where a legacy masking rule record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyMaskingRuleRecord:
    """A legacy masking rule record. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    phone: str
    owner_team: str
    score: float
    amount: float
    rate: float
    drift: float
    threshold: float
    status: LegacyMaskingRuleRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMaskingRuleRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyMaskingRuleRecordStatus) -> bool:
        match self.status:
            case LegacyMaskingRuleRecordStatus.NEW:
                match next_:
                    case LegacyMaskingRuleRecordStatus.RUNNING:
                        return True
                return False
            case LegacyMaskingRuleRecordStatus.QUEUED:
                match next_:
                    case LegacyMaskingRuleRecordStatus.DONE | LegacyMaskingRuleRecordStatus.FAILED:
                        return True
                return False
            case LegacyMaskingRuleRecordStatus.RUNNING:
                return next_ == LegacyMaskingRuleRecordStatus.DONE
            case LegacyMaskingRuleRecordStatus.DONE:
                match next_:
                    case LegacyMaskingRuleRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMaskingRuleRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy masking rule record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.score + self.amount, 2)

    def copy(self) -> LegacyMaskingRuleRecord:
        return LegacyMaskingRuleRecord(
            code=self.code,
            label=self.label,
            limit=self.limit,
            phone=self.phone,
            owner_team=self.owner_team,
            score=self.score,
            amount=self.amount,
            rate=self.rate,
            drift=self.drift,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_masking_rule_record(code: str, label: str) -> LegacyMaskingRuleRecord:
    """Starts a legacy masking rule record in status new."""
    return LegacyMaskingRuleRecord(
        code=code,
        label=label,
        limit=0,
        phone="",
        owner_team="",
        score=0.0,
        amount=0.0,
        rate=0.0,
        drift=0.0,
        threshold=0.0,
        status=LegacyMaskingRuleRecordStatus.NEW,
    )


class LegacyMaskingRuleRecordRule(Protocol):
    """A rule a legacy masking rule record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMaskingRuleRecord) -> list[str]: ...


@dataclass
class LegacyMaskingRuleRecordLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMaskingRuleRecord) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LegacyMaskingRuleRecordCodePrefixRule:
    prefix: str

    def check(self, item: LegacyMaskingRuleRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyMaskingRuleRecordLabelLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleRecordCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleRecordValidator:
    """Runs every rule of a legacy masking rule record."""

    rules: list[LegacyMaskingRuleRecordRule]

    def validate(self, item: LegacyMaskingRuleRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMaskingRuleRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMaskingRuleRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_masking_rule_record_validator() -> LegacyMaskingRuleRecordValidator:
    return LegacyMaskingRuleRecordValidator(
        rules=[LegacyMaskingRuleRecordLimitRangeRule(min=16, max=64), LegacyMaskingRuleRecordCodePrefixRule(prefix="REF"), LegacyMaskingRuleRecordLabelLengthRule(max_length=120), LegacyMaskingRuleRecordCodeLengthRule(max_length=86400)],
    )


class LegacyMaskingRuleRecordStore(Protocol):
    """Keeps legacy masking rule records by code."""

    def find(self, code: str) -> LegacyMaskingRuleRecord | None: ...

    def save(self, item: LegacyMaskingRuleRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMaskingRuleRecord]: ...


@dataclass
class MemoryLegacyMaskingRuleRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMaskingRuleRecord]
    order: list[str]

    def find(self, code: str) -> LegacyMaskingRuleRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMaskingRuleRecord) -> None:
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

    def list(self) -> list[LegacyMaskingRuleRecord]:
        out: list[LegacyMaskingRuleRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_masking_rule_record_store() -> LegacyMaskingRuleRecordStore:
    return MemoryLegacyMaskingRuleRecordStore(items={}, order=[])


@dataclass
class CachedLegacyMaskingRuleRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMaskingRuleRecordStore
    entries: dict[str, LegacyMaskingRuleRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMaskingRuleRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMaskingRuleRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMaskingRuleRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMaskingRuleRecord]:
        return self.inner.list()


def new_cached_legacy_masking_rule_record_store(
    inner: MemoryLegacyMaskingRuleRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyMaskingRuleRecordStore:
    return CachedLegacyMaskingRuleRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMaskingRuleRecordQuery:
    """Selects legacy masking rule records. Empty fields match all."""

    owner_team: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMaskingRuleRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMaskingRuleRecord]) -> list[LegacyMaskingRuleRecord]:
        matched: list[LegacyMaskingRuleRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_masking_rule_records(
    store: LegacyMaskingRuleRecordStore,
    query: LegacyMaskingRuleRecordQuery,
) -> list[LegacyMaskingRuleRecord]:
    return query.apply(store.list())


@dataclass
class LegacyMaskingRuleRecordDesk:
    """Moves legacy masking rule records through their life cycle and keeps a journal of what it did."""

    store: LegacyMaskingRuleRecordStore
    validator: LegacyMaskingRuleRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule record {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMaskingRuleRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMaskingRuleRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_legacy_masking_rule_record_desk(
    store: LegacyMaskingRuleRecordStore,
    clock: Clock,
) -> LegacyMaskingRuleRecordDesk:
    return LegacyMaskingRuleRecordDesk(
        store=store,
        validator=default_legacy_masking_rule_record_validator(),
        clock=clock,
        journal=[],
    )


def legacy_masking_rule_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29627.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29627.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_masking_rule_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-masking-rule-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_masking_rule_record(score: float) -> str:
    """Names the band a legacy masking rule record score falls in."""
    if score < 30.2:
        return "elevated"
    if score < 84.2:
        return "high"
    if score < 84.6:
        return "watch"
    if score < 90.0:
        return "minimal"
    return "low"


def merge_legacy_masking_rule_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
