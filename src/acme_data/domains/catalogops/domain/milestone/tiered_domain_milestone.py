"""Tiered domain milestones: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.ledger.manual_classification_milestone import (
    manual_classification_milestone_bucket,
)
from acme_data.domains.catalogops.classification.ledger.regional_classification_ledger import (
    RegionalClassificationLedger,
)
from acme_data.domains.catalogops.tag_policy.request.seasonal_tag_policy_claim import (
    SeasonalTagPolicyClaim,
    normalize_seasonal_tag_policy_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredDomainMilestoneStatus(StrEnum):
    """Where a tiered domain milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredDomainMilestone:
    """One tiered domain milestone, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    reviewer: str
    batch_size: int
    locale: str
    contact_email: str
    archived: bool
    expires_at: int
    model_id: str
    source: str
    status: TieredDomainMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDomainMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredDomainMilestoneStatus) -> bool:
        match self.status:
            case TieredDomainMilestoneStatus.NEW:
                return next_ == TieredDomainMilestoneStatus.QUEUED or next_ == TieredDomainMilestoneStatus.DONE
            case TieredDomainMilestoneStatus.QUEUED:
                match next_:
                    case TieredDomainMilestoneStatus.DONE:
                        return True
                return False
            case TieredDomainMilestoneStatus.RUNNING:
                match next_:
                    case TieredDomainMilestoneStatus.FAILED:
                        return True
                return False
            case TieredDomainMilestoneStatus.DONE:
                return next_ == TieredDomainMilestoneStatus.FAILED
        return False

    def move_to(self, next_: TieredDomainMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered domain milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.batch_size) * float(self.expires_at), 2)

    def copy(self) -> TieredDomainMilestone:
        return TieredDomainMilestone(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            locale=self.locale,
            contact_email=self.contact_email,
            archived=self.archived,
            expires_at=self.expires_at,
            model_id=self.model_id,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_domain_milestone(code: str, label: str) -> TieredDomainMilestone:
    """Starts a tiered domain milestone in status new."""
    return TieredDomainMilestone(
        code=code,
        label=label,
        dataset_id="",
        reviewer="",
        batch_size=0,
        locale="",
        contact_email="",
        archived=False,
        expires_at=0,
        model_id="",
        source="",
        status=TieredDomainMilestoneStatus.NEW,
    )


class TieredDomainMilestoneRule(Protocol):
    """A rule a tiered domain milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredDomainMilestone) -> list[str]: ...


@dataclass
class TieredDomainMilestoneExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredDomainMilestone) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class TieredDomainMilestoneRequiredCodeRule:
    message: str

    def check(self, item: TieredDomainMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainMilestoneDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredDomainMilestone) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainMilestoneArchivedGuardRule:
    limit: int

    def check(self, item: TieredDomainMilestone) -> list[str]:
        if item.archived and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredDomainMilestoneBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredDomainMilestone) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredDomainMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: TieredDomainMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainMilestoneValidator:
    """Runs every rule of a tiered domain milestone."""

    rules: list[TieredDomainMilestoneRule]

    def validate(self, item: TieredDomainMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredDomainMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDomainMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_domain_milestone_validator() -> TieredDomainMilestoneValidator:
    return TieredDomainMilestoneValidator(
        rules=[TieredDomainMilestoneExpiresAtRangeRule(min=64, max=1000), TieredDomainMilestoneRequiredCodeRule(message="tiered domain milestone needs this field"), TieredDomainMilestoneDatasetIdLengthRule(max_length=80), TieredDomainMilestoneArchivedGuardRule(limit=255), TieredDomainMilestoneBatchSizeRangeRule(min=64, max=80), TieredDomainMilestoneCodeLengthRule(max_length=120)],
    )


class TieredDomainMilestoneStore(Protocol):
    """Keeps tiered domain milestones by code."""

    def find(self, code: str) -> TieredDomainMilestone | None: ...

    def save(self, item: TieredDomainMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDomainMilestone]: ...


@dataclass
class MemoryTieredDomainMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDomainMilestone]
    order: list[str]

    def find(self, code: str) -> TieredDomainMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDomainMilestone) -> None:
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

    def list(self) -> list[TieredDomainMilestone]:
        out: list[TieredDomainMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_domain_milestone_store() -> TieredDomainMilestoneStore:
    return MemoryTieredDomainMilestoneStore(items={}, order=[])


@dataclass
class CachedTieredDomainMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDomainMilestoneStore
    entries: dict[str, TieredDomainMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDomainMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDomainMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDomainMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDomainMilestone]:
        return self.inner.list()


def new_cached_tiered_domain_milestone_store(
    inner: MemoryTieredDomainMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TieredDomainMilestoneStore:
    return CachedTieredDomainMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDomainMilestoneQuery:
    """Selects tiered domain milestones. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDomainMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDomainMilestone]) -> list[TieredDomainMilestone]:
        matched: list[TieredDomainMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_domain_milestones(
    store: TieredDomainMilestoneStore,
    query: TieredDomainMilestoneQuery,
) -> list[TieredDomainMilestone]:
    return query.apply(store.list())


@dataclass
class TieredDomainMilestoneDesk:
    """Moves tiered domain milestones through their life cycle and keeps a journal of what it did."""

    store: TieredDomainMilestoneStore
    validator: TieredDomainMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDomainMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDomainMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_domain_milestone_desk(store: TieredDomainMilestoneStore, clock: Clock) -> TieredDomainMilestoneDesk:
    return TieredDomainMilestoneDesk(
        store=store,
        validator=default_tiered_domain_milestone_validator(),
        clock=clock,
        journal=[],
    )


def tiered_domain_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_domain_milestone_code(code: str) -> str:
    """Puts a tiered domain milestone code in its canonical TDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TDM-"):
        return clean
    return f"TDM-{clean.replace(' ', '-')}"


def tiered_domain_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7830.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7830.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_domain_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_classification_ledgers_for_milestone(
    items: list[RegionalClassificationLedger],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_tiered_domain_milestones_from_ledger(
    items: list[RegionalClassificationLedger],
) -> list[TieredDomainMilestone]:
    out: list[TieredDomainMilestone] = []
    for item in items:
        derived = new_tiered_domain_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_tiered_domain_milestone(item: TieredDomainMilestone) -> str:
    return manual_classification_milestone_bucket(item.effective_exposure())


def summarize_seasonal_tag_policy_claims_for_milestone(items: list[SeasonalTagPolicyClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_domain_milestones_from_claim(items: list[SeasonalTagPolicyClaim]) -> list[TieredDomainMilestone]:
    out: list[TieredDomainMilestone] = []
    for item in items:
        derived = new_tiered_domain_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_tiered_domain_milestone_extra(item: TieredDomainMilestone) -> str:
    return normalize_seasonal_tag_policy_claim_code(item.code)
