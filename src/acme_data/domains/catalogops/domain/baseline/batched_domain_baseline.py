"""Batched domain baselines: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_request.classification_claim import (
    ClassificationClaim,
)
from acme_data.domains.catalogops.classification.classification_request.rolling_classification_group import (
    rolling_classification_group_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedDomainBaselineStatus(StrEnum):
    """Where a batched domain baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedDomainBaseline:
    """A batched domain baseline as the domain team keeps it."""

    code: str
    name: str
    locale: str
    model_id: str
    limit: int
    external_ref: str
    status: BatchedDomainBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDomainBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedDomainBaselineStatus) -> bool:
        match self.status:
            case BatchedDomainBaselineStatus.PROPOSED:
                return next_ == BatchedDomainBaselineStatus.APPROVED or next_ == BatchedDomainBaselineStatus.REJECTED
            case BatchedDomainBaselineStatus.APPROVED:
                return next_ == BatchedDomainBaselineStatus.REJECTED or next_ == BatchedDomainBaselineStatus.WITHDRAWN
            case BatchedDomainBaselineStatus.REJECTED:
                match next_:
                    case BatchedDomainBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDomainBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched domain baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> BatchedDomainBaseline:
        return BatchedDomainBaseline(
            code=self.code,
            name=self.name,
            locale=self.locale,
            model_id=self.model_id,
            limit=self.limit,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_domain_baseline(code: str, name: str) -> BatchedDomainBaseline:
    """Starts a batched domain baseline in status proposed."""
    return BatchedDomainBaseline(
        code=code,
        name=name,
        locale="",
        model_id="",
        limit=0,
        external_ref="",
        status=BatchedDomainBaselineStatus.PROPOSED,
    )


class BatchedDomainBaselineRule(Protocol):
    """A rule a batched domain baseline must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDomainBaseline) -> list[str]: ...


@dataclass
class BatchedDomainBaselineLocaleLengthRule:
    max_length: int

    def check(self, item: BatchedDomainBaseline) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDomainBaselineRequiredModelIdRule:
    message: str

    def check(self, item: BatchedDomainBaseline) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainBaselineNameLengthRule:
    max_length: int

    def check(self, item: BatchedDomainBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDomainBaselineRequiredCodeRule:
    message: str

    def check(self, item: BatchedDomainBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainBaselineValidator:
    """Runs every rule of a batched domain baseline."""

    rules: list[BatchedDomainBaselineRule]

    def validate(self, item: BatchedDomainBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedDomainBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDomainBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_domain_baseline_validator() -> BatchedDomainBaselineValidator:
    return BatchedDomainBaselineValidator(
        rules=[BatchedDomainBaselineLocaleLengthRule(max_length=80), BatchedDomainBaselineRequiredModelIdRule(message="batched domain baseline needs this field"), BatchedDomainBaselineNameLengthRule(max_length=32), BatchedDomainBaselineRequiredCodeRule(message="batched domain baseline needs this field")],
    )


class BatchedDomainBaselineStore(Protocol):
    """Keeps batched domain baselines by code."""

    def find(self, code: str) -> BatchedDomainBaseline | None: ...

    def save(self, item: BatchedDomainBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDomainBaseline]: ...


@dataclass
class MemoryBatchedDomainBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDomainBaseline]
    order: list[str]

    def find(self, code: str) -> BatchedDomainBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDomainBaseline) -> None:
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

    def list(self) -> list[BatchedDomainBaseline]:
        out: list[BatchedDomainBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_domain_baseline_store() -> BatchedDomainBaselineStore:
    return MemoryBatchedDomainBaselineStore(items={}, order=[])


@dataclass
class CachedBatchedDomainBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDomainBaselineStore
    entries: dict[str, BatchedDomainBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDomainBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDomainBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDomainBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDomainBaseline]:
        return self.inner.list()


def new_cached_batched_domain_baseline_store(
    inner: MemoryBatchedDomainBaselineStore,
    ttl: int,
    clock: Clock,
) -> BatchedDomainBaselineStore:
    return CachedBatchedDomainBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDomainBaselineQuery:
    """Selects batched domain baselines. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDomainBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDomainBaseline]) -> list[BatchedDomainBaseline]:
        matched: list[BatchedDomainBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_domain_baselines(
    store: BatchedDomainBaselineStore,
    query: BatchedDomainBaselineQuery,
) -> list[BatchedDomainBaseline]:
    return query.apply(store.list())


class BatchedDomainBaselineFactor(Protocol):
    """One step of the batched domain baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float: ...


@dataclass
class TieredBatchedDomainBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedDomainBaselineLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedBatchedDomainBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedDomainBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedDomainBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedDomainBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDomainBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedDomainBaselineEngine:
    """Runs the batched domain baseline steps in order and keeps a trace of each."""

    steps: list[BatchedDomainBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedDomainBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedDomainBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_domain_baseline_engine(flags: Registry) -> BatchedDomainBaselineEngine:
    return BatchedDomainBaselineEngine(
        steps=[TieredBatchedDomainBaselineAdjuster(bounds=[342.0, 4068.0, 8545.0, 9645.0], rates=[0.94, 1.0, 0.94, 1.04]), BatchedDomainBaselineLimitOffsetAdjuster(weight=1.06), FlaggedBatchedDomainBaselineAdjuster(flags=flags, flag="batched-domain-baseline-capped", percent=2.1), MinimumBatchedDomainBaselineAdjuster(minimum=6.2), RoundingBatchedDomainBaselineAdjuster(step=5.0), CapBatchedDomainBaselineAdjuster(cap=11250.0)],
        trace=[],
        floor=4.3,
        ceiling=13202.8,
    )


@dataclass
class BatchedDomainBaselineWorkflow:
    """Moves batched domain baselines through their life cycle and keeps a journal of what it did."""

    store: BatchedDomainBaselineStore
    validator: BatchedDomainBaselineValidator
    clock: Clock
    journal: list[str]
    engine: BatchedDomainBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDomainBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDomainBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain baseline {code} not found")
        result = self.engine.evaluate(item)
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


def new_batched_domain_baseline_workflow(
    store: BatchedDomainBaselineStore,
    clock: Clock,
    flags: Registry,
) -> BatchedDomainBaselineWorkflow:
    return BatchedDomainBaselineWorkflow(
        store=store,
        validator=default_batched_domain_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_domain_baseline_engine(flags),
    )


def batched_domain_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_batched_domain_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-domain-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_domain_baseline_code(code: str) -> str:
    """Puts a batched domain baseline code in its canonical BDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDB-"):
        return clean
    return f"BDB-{clean.replace(' ', '-')}"


def batched_domain_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96531.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96531.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_classification_claims_for_baseline(items: list[ClassificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_batched_domain_baselines_from_claim(items: list[ClassificationClaim]) -> list[BatchedDomainBaseline]:
    out: list[BatchedDomainBaseline] = []
    for item in items:
        derived = new_batched_domain_baseline(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_batched_domain_baseline(item: BatchedDomainBaseline) -> float:
    return rolling_classification_group_weight(8, True)
