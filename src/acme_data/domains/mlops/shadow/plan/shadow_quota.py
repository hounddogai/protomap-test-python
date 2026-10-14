"""Shadow quotas: the record, its validation rules, stores, workflow, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.exception.evaluation_agreement import evaluation_agreement_weight
from acme_data.domains.mlops.evaluation.exception.evaluation_exception import EvaluationException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ShadowQuotaStatus(StrEnum):
    """Where a shadow quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowQuota:
    """A shadow quota as the shadow team keeps it."""

    code: str
    label: str
    discount: float
    accuracy: float
    partition: str
    version: int
    revision: int
    maximum: float
    model_id: str
    active: bool
    unit: str
    status: ShadowQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowQuotaStatus) -> bool:
        match self.status:
            case ShadowQuotaStatus.NEW:
                match next_:
                    case ShadowQuotaStatus.DONE:
                        return True
                return False
            case ShadowQuotaStatus.QUEUED:
                return next_ == ShadowQuotaStatus.RUNNING or next_ == ShadowQuotaStatus.FAILED
            case ShadowQuotaStatus.RUNNING:
                return next_ == ShadowQuotaStatus.DONE or next_ == ShadowQuotaStatus.FAILED
            case ShadowQuotaStatus.DONE:
                match next_:
                    case ShadowQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'shadow quota'} {self.code}"

    def net_total(self) -> float:
        return round(self.discount * float(self.revision), 2)

    def copy(self) -> ShadowQuota:
        return ShadowQuota(
            code=self.code,
            label=self.label,
            discount=self.discount,
            accuracy=self.accuracy,
            partition=self.partition,
            version=self.version,
            revision=self.revision,
            maximum=self.maximum,
            model_id=self.model_id,
            active=self.active,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_shadow_quota(code: str, label: str) -> ShadowQuota:
    """Starts a shadow quota in status new."""
    return ShadowQuota(
        code=code,
        label=label,
        discount=0.0,
        accuracy=0.0,
        partition="",
        version=0,
        revision=0,
        maximum=0.0,
        model_id="",
        active=False,
        unit="",
        status=ShadowQuotaStatus.NEW,
    )


class ShadowQuotaRule(Protocol):
    """A rule a shadow quota must pass. Check returns its problems, or none."""

    def check(self, item: ShadowQuota) -> list[str]: ...


@dataclass
class ShadowQuotaPartitionLengthRule:
    max_length: int

    def check(self, item: ShadowQuota) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowQuotaRequiredModelIdRule:
    message: str

    def check(self, item: ShadowQuota) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowQuotaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ShadowQuota) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ShadowQuotaRequiredPartitionRule:
    message: str

    def check(self, item: ShadowQuota) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowQuotaModelIdLengthRule:
    max_length: int

    def check(self, item: ShadowQuota) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowQuotaValidator:
    """Runs every rule of a shadow quota."""

    rules: list[ShadowQuotaRule]

    def validate(self, item: ShadowQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_quota_validator() -> ShadowQuotaValidator:
    return ShadowQuotaValidator(
        rules=[ShadowQuotaPartitionLengthRule(max_length=80), ShadowQuotaRequiredModelIdRule(message="shadow quota needs this field"), ShadowQuotaVersionRangeRule(min=255, max=255), ShadowQuotaRequiredPartitionRule(message="shadow quota needs an entry"), ShadowQuotaModelIdLengthRule(max_length=32)],
    )


class ShadowQuotaStore(Protocol):
    """Keeps shadow quotas by code."""

    def find(self, code: str) -> ShadowQuota | None: ...

    def save(self, item: ShadowQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowQuota]: ...


@dataclass
class MemoryShadowQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowQuota]
    order: list[str]

    def find(self, code: str) -> ShadowQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowQuota) -> None:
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

    def list(self) -> list[ShadowQuota]:
        out: list[ShadowQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_quota_store() -> ShadowQuotaStore:
    return MemoryShadowQuotaStore(items={}, order=[])


@dataclass
class CachedShadowQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowQuotaStore
    entries: dict[str, ShadowQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowQuota]:
        return self.inner.list()


def new_cached_shadow_quota_store(inner: MemoryShadowQuotaStore, ttl: int, clock: Clock) -> ShadowQuotaStore:
    return CachedShadowQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowQuotaQuery:
    """Selects shadow quotas. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowQuota) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowQuota]) -> list[ShadowQuota]:
        matched: list[ShadowQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_quotas(store: ShadowQuotaStore, query: ShadowQuotaQuery) -> list[ShadowQuota]:
    return query.apply(store.list())


@dataclass
class ShadowQuotaDesk:
    """Moves shadow quotas through their life cycle and keeps a journal of what it did."""

    store: ShadowQuotaStore
    validator: ShadowQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_shadow_quota_desk(store: ShadowQuotaStore, clock: Clock) -> ShadowQuotaDesk:
    return ShadowQuotaDesk(store=store, validator=default_shadow_quota_validator(), clock=clock, journal=[])


def shadow_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def shadow_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1950.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1950.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_shadow_quota_code(code: str) -> str:
    """Puts a shadow quota code in its canonical SQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQ-"):
        return clean
    return f"SQ-{clean.replace(' ', '-')}"


def summarize_evaluation_exceptions_for_quota(items: list[EvaluationException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_shadow_quotas_from_exception(items: list[EvaluationException]) -> list[ShadowQuota]:
    out: list[ShadowQuota] = []
    for item in items:
        derived = new_shadow_quota(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_shadow_quota(item: ShadowQuota) -> float:
    return evaluation_agreement_weight(9, True)
