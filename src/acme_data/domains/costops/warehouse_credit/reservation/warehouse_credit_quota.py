"""Warehouse credit quotas: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.budget_variance.batched_budget_batch import (
    BatchedBudgetBatch,
    batched_budget_batch_bucket,
)
from acme_data.domains.costops.warehouse_credit.claim.batched_warehouse_credit_exception import (
    normalize_batched_warehouse_credit_exception_code,
)
from acme_data.domains.costops.warehouse_credit.claim.legacy_warehouse_credit_claim import (
    LegacyWarehouseCreditClaim,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WarehouseCreditQuotaStatus(StrEnum):
    """Where a warehouse credit quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WarehouseCreditQuota:
    """One warehouse credit quota, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    threshold: float
    phone: str
    dataset_id: str
    approved: bool
    status: WarehouseCreditQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditQuotaStatus) -> bool:
        match self.status:
            case WarehouseCreditQuotaStatus.PROPOSED:
                match next_:
                    case WarehouseCreditQuotaStatus.WITHDRAWN:
                        return True
                return False
            case WarehouseCreditQuotaStatus.APPROVED:
                return next_ == WarehouseCreditQuotaStatus.WITHDRAWN
            case WarehouseCreditQuotaStatus.REJECTED:
                return next_ == WarehouseCreditQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: WarehouseCreditQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'warehouse credit quota'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> WarehouseCreditQuota:
        return WarehouseCreditQuota(
            code=self.code,
            name=self.name,
            visible=self.visible,
            threshold=self.threshold,
            phone=self.phone,
            dataset_id=self.dataset_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_warehouse_credit_quota(code: str, name: str) -> WarehouseCreditQuota:
    """Starts a warehouse credit quota in status proposed."""
    return WarehouseCreditQuota(
        code=code,
        name=name,
        visible=False,
        threshold=0.0,
        phone="",
        dataset_id="",
        approved=False,
        status=WarehouseCreditQuotaStatus.PROPOSED,
    )


class WarehouseCreditQuotaRule(Protocol):
    """A rule a warehouse credit quota must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditQuota) -> list[str]: ...


@dataclass
class WarehouseCreditQuotaCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditQuotaRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditQuotaCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditQuotaNameLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditQuotaVisibleGuardRule:
    limit: float

    def check(self, item: WarehouseCreditQuota) -> list[str]:
        if item.visible and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while visible"]
        return []


@dataclass
class WarehouseCreditQuotaValidator:
    """Runs every rule of a warehouse credit quota."""

    rules: list[WarehouseCreditQuotaRule]

    def validate(self, item: WarehouseCreditQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_quota_validator() -> WarehouseCreditQuotaValidator:
    return WarehouseCreditQuotaValidator(
        rules=[WarehouseCreditQuotaCodePrefixRule(prefix="Q"), WarehouseCreditQuotaRequiredCodeRule(message="warehouse credit quota needs this field"), WarehouseCreditQuotaCodeLengthRule(max_length=255), WarehouseCreditQuotaNameLengthRule(max_length=32), WarehouseCreditQuotaVisibleGuardRule(limit=3.6)],
    )


class WarehouseCreditQuotaStore(Protocol):
    """Keeps warehouse credit quotas by code."""

    def find(self, code: str) -> WarehouseCreditQuota | None: ...

    def save(self, item: WarehouseCreditQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditQuota]: ...


@dataclass
class MemoryWarehouseCreditQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditQuota]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditQuota) -> None:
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

    def list(self) -> list[WarehouseCreditQuota]:
        out: list[WarehouseCreditQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_quota_store() -> WarehouseCreditQuotaStore:
    return MemoryWarehouseCreditQuotaStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditQuotaStore
    entries: dict[str, WarehouseCreditQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditQuota]:
        return self.inner.list()


def new_cached_warehouse_credit_quota_store(
    inner: MemoryWarehouseCreditQuotaStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditQuotaStore:
    return CachedWarehouseCreditQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditQuotaQuery:
    """Selects warehouse credit quotas. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditQuota]) -> list[WarehouseCreditQuota]:
        matched: list[WarehouseCreditQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_quotas(
    store: WarehouseCreditQuotaStore,
    query: WarehouseCreditQuotaQuery,
) -> list[WarehouseCreditQuota]:
    return query.apply(store.list())


class WarehouseCreditQuotaFactor(Protocol):
    """One step of the warehouse credit quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditQuota, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWarehouseCreditQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWarehouseCreditQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WarehouseCreditQuotaEngine:
    """Runs the warehouse credit quota steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditQuota) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_quota_engine() -> WarehouseCreditQuotaEngine:
    return WarehouseCreditQuotaEngine(
        steps=[MinimumWarehouseCreditQuotaAdjuster(minimum=2.6), PercentWarehouseCreditQuotaAdjuster(percent=-3.3), TieredWarehouseCreditQuotaAdjuster(bounds=[1762.0, 3328.0, 5479.0, 9975.0], rates=[0.93, 0.86, 0.81, 1.1]), CapWarehouseCreditQuotaAdjuster(cap=8260.0)],
        trace=[],
        floor=2.8,
        ceiling=60512.1,
    )


@dataclass
class WarehouseCreditQuotaView:
    """How screens and exports show a warehouse credit quota."""

    code_text: str
    name_text: str
    visible: str
    threshold_text: str
    phone: str
    dataset_id_text: str
    approved: str
    status_label: str


def to_warehouse_credit_quota_view(item: WarehouseCreditQuota) -> WarehouseCreditQuotaView:
    return WarehouseCreditQuotaView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        visible=f"{item.visible}",
        threshold_text=format(item.threshold, ".2f"),
        phone=truncate(item.phone, 40),
        dataset_id_text=item.dataset_id,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_quota_views(items: list[WarehouseCreditQuota]) -> list[WarehouseCreditQuotaView]:
    views: list[WarehouseCreditQuotaView] = []
    for item in items:
        views.append(to_warehouse_credit_quota_view(item))
    return views


def sum_warehouse_credit_quota_view(view: WarehouseCreditQuotaView) -> float:
    parsed_threshold = float(view.threshold_text)
    return parsed_threshold


@dataclass
class WarehouseCreditQuotaManager:
    """Moves warehouse credit quotas through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditQuotaStore
    validator: WarehouseCreditQuotaValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit quota {code} not found")
        result = self.engine.run(item)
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


def new_warehouse_credit_quota_manager(
    store: WarehouseCreditQuotaStore,
    clock: Clock,
) -> WarehouseCreditQuotaManager:
    return WarehouseCreditQuotaManager(
        store=store,
        validator=default_warehouse_credit_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_quota_engine(),
    )


def warehouse_credit_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_warehouse_credit_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_warehouse_credit_quota_code(code: str) -> str:
    """Puts a warehouse credit quota code in its canonical WCQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCQ-"):
        return clean
    return f"WCQ-{clean.replace(' ', '-')}"


def classify_warehouse_credit_quota(score: float) -> str:
    """Names the band a warehouse credit quota score falls in."""
    if score < 56.0:
        return "medium"
    if score < 71.0:
        return "ok"
    return "elevated"


def summarize_legacy_warehouse_credit_claims_for_quota(items: list[LegacyWarehouseCreditClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_warehouse_credit_quotas_from_claim(
    items: list[LegacyWarehouseCreditClaim],
) -> list[WarehouseCreditQuota]:
    out: list[WarehouseCreditQuota] = []
    for item in items:
        derived = new_warehouse_credit_quota(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_warehouse_credit_quota(item: WarehouseCreditQuota) -> str:
    return normalize_batched_warehouse_credit_exception_code(item.code)


def summarize_batched_budget_batches_for_quota(items: list[BatchedBudgetBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_warehouse_credit_quotas_from_batch(items: list[BatchedBudgetBatch]) -> list[WarehouseCreditQuota]:
    out: list[WarehouseCreditQuota] = []
    for item in items:
        derived = new_warehouse_credit_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_warehouse_credit_quota(item: WarehouseCreditQuota) -> str:
    return batched_budget_batch_bucket(item.measured_value())
