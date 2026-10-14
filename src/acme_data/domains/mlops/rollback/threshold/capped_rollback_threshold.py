"""Capped rollback thresholds: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.ledger.shadow_batch import ShadowBatch, shadow_batch_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CappedRollbackThresholdStatus(StrEnum):
    """Where a capped rollback threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedRollbackThreshold:
    """One capped rollback threshold, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    sample_rate: float
    dataset_id: str
    bytes_scanned: int
    version: int
    revision: int
    status: CappedRollbackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRollbackThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedRollbackThresholdStatus) -> bool:
        match self.status:
            case CappedRollbackThresholdStatus.DRAFT:
                match next_:
                    case CappedRollbackThresholdStatus.PENDING | CappedRollbackThresholdStatus.CLOSED:
                        return True
                return False
            case CappedRollbackThresholdStatus.PENDING:
                match next_:
                    case CappedRollbackThresholdStatus.ACTIVE | CappedRollbackThresholdStatus.CLOSED:
                        return True
                return False
            case CappedRollbackThresholdStatus.ACTIVE:
                match next_:
                    case CappedRollbackThresholdStatus.SUSPENDED | CappedRollbackThresholdStatus.CLOSED:
                        return True
                return False
            case CappedRollbackThresholdStatus.SUSPENDED:
                match next_:
                    case CappedRollbackThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRollbackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rollback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.version) * float(self.revision), 2)

    def copy(self) -> CappedRollbackThreshold:
        return CappedRollbackThreshold(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rollback_threshold(code: str, name: str) -> CappedRollbackThreshold:
    """Starts a capped rollback threshold in status draft."""
    return CappedRollbackThreshold(
        code=code,
        name=name,
        pinned=False,
        sample_rate=0.0,
        dataset_id="",
        bytes_scanned=0,
        version=0,
        revision=0,
        status=CappedRollbackThresholdStatus.DRAFT,
    )


class CappedRollbackThresholdRule(Protocol):
    """A rule a capped rollback threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedRollbackThreshold) -> list[str]: ...


@dataclass
class CappedRollbackThresholdRequiredDatasetIdRule:
    message: str

    def check(self, item: CappedRollbackThreshold) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRollbackThresholdDatasetIdLengthRule:
    max_length: int

    def check(self, item: CappedRollbackThreshold) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackThresholdCodeLengthRule:
    max_length: int

    def check(self, item: CappedRollbackThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackThresholdBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedRollbackThreshold) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class CappedRollbackThresholdValidator:
    """Runs every rule of a capped rollback threshold."""

    rules: list[CappedRollbackThresholdRule]

    def validate(self, item: CappedRollbackThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedRollbackThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRollbackThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rollback_threshold_validator() -> CappedRollbackThresholdValidator:
    return CappedRollbackThresholdValidator(
        rules=[CappedRollbackThresholdRequiredDatasetIdRule(message="capped rollback threshold needs an entry"), CappedRollbackThresholdDatasetIdLengthRule(max_length=64), CappedRollbackThresholdCodeLengthRule(max_length=1000), CappedRollbackThresholdBytesScannedRangeRule(min=1000, max=86400)],
    )


class CappedRollbackThresholdStore(Protocol):
    """Keeps capped rollback thresholds by code."""

    def find(self, code: str) -> CappedRollbackThreshold | None: ...

    def save(self, item: CappedRollbackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRollbackThreshold]: ...


@dataclass
class MemoryCappedRollbackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRollbackThreshold]
    order: list[str]

    def find(self, code: str) -> CappedRollbackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRollbackThreshold) -> None:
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

    def list(self) -> list[CappedRollbackThreshold]:
        out: list[CappedRollbackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rollback_threshold_store() -> CappedRollbackThresholdStore:
    return MemoryCappedRollbackThresholdStore(items={}, order=[])


@dataclass
class CachedCappedRollbackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRollbackThresholdStore
    entries: dict[str, CappedRollbackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRollbackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRollbackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRollbackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRollbackThreshold]:
        return self.inner.list()


def new_cached_capped_rollback_threshold_store(
    inner: MemoryCappedRollbackThresholdStore,
    ttl: int,
    clock: Clock,
) -> CappedRollbackThresholdStore:
    return CachedCappedRollbackThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRollbackThresholdQuery:
    """Selects capped rollback thresholds. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRollbackThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRollbackThreshold]) -> list[CappedRollbackThreshold]:
        matched: list[CappedRollbackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rollback_thresholds(
    store: CappedRollbackThresholdStore,
    query: CappedRollbackThresholdQuery,
) -> list[CappedRollbackThreshold]:
    return query.apply(store.list())


class CappedRollbackThresholdFactor(Protocol):
    """One step of the capped rollback threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRollbackThreshold, value: float) -> float: ...


@dataclass
class NameCappedRollbackThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedRollbackThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedRollbackThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRollbackThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedRollbackThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedRollbackThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedRollbackThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedRollbackThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedRollbackThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedRollbackThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedRollbackThresholdEngine:
    """Runs the capped rollback threshold steps in order and keeps a trace of each."""

    steps: list[CappedRollbackThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedRollbackThreshold) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedRollbackThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_rollback_threshold_engine(flags: Registry) -> CappedRollbackThresholdEngine:
    return CappedRollbackThresholdEngine(
        steps=[NameCappedRollbackThresholdAdjuster(factors={"north": 1.36}), CapCappedRollbackThresholdAdjuster(cap=25419.0), PercentCappedRollbackThresholdAdjuster(percent=-8.0), RoundingCappedRollbackThresholdAdjuster(step=1.0), FlaggedCappedRollbackThresholdAdjuster(flags=flags, flag="capped-rollback-threshold-strict", percent=0.0)],
        trace=[],
        floor=3.6,
        ceiling=51289.1,
    )


@dataclass
class CappedRollbackThresholdView:
    """How screens and exports show a capped rollback threshold."""

    code: str
    name: str
    pinned_text: str
    sample_rate: str
    dataset_id: str
    bytes_scanned: str
    version: str
    revision: str
    status_label: str


def to_capped_rollback_threshold_view(item: CappedRollbackThreshold) -> CappedRollbackThresholdView:
    return CappedRollbackThresholdView(
        code=item.code,
        name=item.name,
        pinned_text=f"{item.pinned}",
        sample_rate=format(item.sample_rate, ".2f"),
        dataset_id=item.dataset_id,
        bytes_scanned=str(item.bytes_scanned),
        version=str(item.version),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_capped_rollback_threshold_views(items: list[CappedRollbackThreshold]) -> list[CappedRollbackThresholdView]:
    views: list[CappedRollbackThresholdView] = []
    for item in items:
        views.append(to_capped_rollback_threshold_view(item))
    return views


def sum_capped_rollback_threshold_view(view: CappedRollbackThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_version = int(view.version)
    return parsed_sample_rate + float(parsed_bytes_scanned) + float(parsed_version)


@dataclass
class CappedRollbackThresholdManager:
    """Moves capped rollback thresholds through their life cycle and keeps a journal of what it did."""

    store: CappedRollbackThresholdStore
    validator: CappedRollbackThresholdValidator
    clock: Clock
    journal: list[str]
    engine: CappedRollbackThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rollback threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRollbackThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rollback threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRollbackThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rollback threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_capped_rollback_threshold_manager(
    store: CappedRollbackThresholdStore,
    clock: Clock,
    flags: Registry,
) -> CappedRollbackThresholdManager:
    return CappedRollbackThresholdManager(
        store=store,
        validator=default_capped_rollback_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_rollback_threshold_engine(flags),
    )


def capped_rollback_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36573.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36573.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_rollback_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_rollback_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_rollback_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_shadow_batches_for_threshold(items: list[ShadowBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_capped_rollback_thresholds_from_batch(items: list[ShadowBatch]) -> list[CappedRollbackThreshold]:
    out: list[CappedRollbackThreshold] = []
    for item in items:
        derived = new_capped_rollback_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_capped_rollback_threshold(item: CappedRollbackThreshold) -> str:
    return shadow_batch_bucket(item.effective_exposure())
