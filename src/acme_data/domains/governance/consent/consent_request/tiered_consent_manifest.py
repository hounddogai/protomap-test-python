"""Tiered consent manifests: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.slot.batched_retention_slot import BatchedRetentionSlot
from acme_data.domains.governance.retention.slot.strict_retention_agreement import strict_retention_agreement_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredConsentManifestStatus(StrEnum):
    """Where a tiered consent manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredConsentManifest:
    """A tiered consent manifest. Its code is unique within a tenant."""

    code: str
    label: str
    ceiling: float
    amount: float
    weight: float
    currency: str
    sequence: int
    status: TieredConsentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConsentManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredConsentManifestStatus) -> bool:
        match self.status:
            case TieredConsentManifestStatus.PLANNED:
                match next_:
                    case TieredConsentManifestStatus.COMPLETED | TieredConsentManifestStatus.CANCELLED:
                        return True
                return False
            case TieredConsentManifestStatus.SCHEDULED:
                match next_:
                    case TieredConsentManifestStatus.COMPLETED:
                        return True
                return False
            case TieredConsentManifestStatus.IN_PROGRESS:
                match next_:
                    case TieredConsentManifestStatus.CANCELLED:
                        return True
                return False
            case TieredConsentManifestStatus.COMPLETED:
                return next_ == TieredConsentManifestStatus.CANCELLED
        return False

    def move_to(self, next_: TieredConsentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered consent manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.sequence) - self.ceiling, 2)

    def copy(self) -> TieredConsentManifest:
        return TieredConsentManifest(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            amount=self.amount,
            weight=self.weight,
            currency=self.currency,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_consent_manifest(code: str, label: str) -> TieredConsentManifest:
    """Starts a tiered consent manifest in status planned."""
    return TieredConsentManifest(
        code=code,
        label=label,
        ceiling=0.0,
        amount=0.0,
        weight=0.0,
        currency="",
        sequence=0,
        status=TieredConsentManifestStatus.PLANNED,
    )


class TieredConsentManifestRule(Protocol):
    """A rule a tiered consent manifest must pass. Check returns its problems, or none."""

    def check(self, item: TieredConsentManifest) -> list[str]: ...


@dataclass
class TieredConsentManifestSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredConsentManifest) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConsentManifestCodePrefixRule:
    prefix: str

    def check(self, item: TieredConsentManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredConsentManifestWeightRangeRule:
    min: float
    max: float

    def check(self, item: TieredConsentManifest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class TieredConsentManifestAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredConsentManifest) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class TieredConsentManifestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: TieredConsentManifest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class TieredConsentManifestRequiredCodeRule:
    message: str

    def check(self, item: TieredConsentManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredConsentManifestValidator:
    """Runs every rule of a tiered consent manifest."""

    rules: list[TieredConsentManifestRule]

    def validate(self, item: TieredConsentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConsentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConsentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_consent_manifest_validator() -> TieredConsentManifestValidator:
    return TieredConsentManifestValidator(
        rules=[TieredConsentManifestSequenceRangeRule(min=32, max=120), TieredConsentManifestCodePrefixRule(prefix="ACM"), TieredConsentManifestWeightRangeRule(min=6.9, max=2339.8), TieredConsentManifestAmountRangeRule(min=1.1, max=4161.7), TieredConsentManifestCeilingRangeRule(min=9.3, max=3269.0), TieredConsentManifestRequiredCodeRule(message="tiered consent manifest needs this field")],
    )


class TieredConsentManifestStore(Protocol):
    """Keeps tiered consent manifests by code."""

    def find(self, code: str) -> TieredConsentManifest | None: ...

    def save(self, item: TieredConsentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConsentManifest]: ...


@dataclass
class MemoryTieredConsentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConsentManifest]
    order: list[str]

    def find(self, code: str) -> TieredConsentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConsentManifest) -> None:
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

    def list(self) -> list[TieredConsentManifest]:
        out: list[TieredConsentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_consent_manifest_store() -> TieredConsentManifestStore:
    return MemoryTieredConsentManifestStore(items={}, order=[])


@dataclass
class CachedTieredConsentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConsentManifestStore
    entries: dict[str, TieredConsentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConsentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConsentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConsentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConsentManifest]:
        return self.inner.list()


def new_cached_tiered_consent_manifest_store(
    inner: MemoryTieredConsentManifestStore,
    ttl: int,
    clock: Clock,
) -> TieredConsentManifestStore:
    return CachedTieredConsentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConsentManifestQuery:
    """Selects tiered consent manifests. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConsentManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConsentManifest]) -> list[TieredConsentManifest]:
        matched: list[TieredConsentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_consent_manifests(
    store: TieredConsentManifestStore,
    query: TieredConsentManifestQuery,
) -> list[TieredConsentManifest]:
    return query.apply(store.list())


@dataclass
class TieredConsentManifestReport:
    """Totals of tiered consent manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tiered_consent_manifest_report(
    title: str,
    items: list[TieredConsentManifest],
    clock: Clock,
) -> TieredConsentManifestReport:
    groups: dict[str, list[TieredConsentManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredConsentManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return TieredConsentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredConsentManifestDesk:
    """Moves tiered consent manifests through their life cycle and keeps a journal of what it did."""

    store: TieredConsentManifestStore
    validator: TieredConsentManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered consent manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredConsentManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered consent manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredConsentManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_tiered_consent_manifest_desk(store: TieredConsentManifestStore, clock: Clock) -> TieredConsentManifestDesk:
    return TieredConsentManifestDesk(
        store=store,
        validator=default_tiered_consent_manifest_validator(),
        clock=clock,
        journal=[],
    )


def tiered_consent_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27631.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27631.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_consent_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_retention_slots_for_manifest(items: list[BatchedRetentionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_tiered_consent_manifests_from_slot(items: list[BatchedRetentionSlot]) -> list[TieredConsentManifest]:
    out: list[TieredConsentManifest] = []
    for item in items:
        derived = new_tiered_consent_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_tiered_consent_manifest(item: TieredConsentManifest) -> float:
    return strict_retention_agreement_weight(1, True)
