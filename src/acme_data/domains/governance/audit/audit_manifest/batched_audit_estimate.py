"""Batched audit estimates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedAuditEstimateStatus(StrEnum):
    """Where a batched audit estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedAuditEstimate:
    """A batched audit estimate as the audit team keeps it."""

    code: str
    name: str
    window_days: int
    pinned: bool
    visible: bool
    checksum: str
    model_id: str
    owner_team: str
    unit: str
    drift: float
    status: BatchedAuditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditEstimateStatus) -> bool:
        match self.status:
            case BatchedAuditEstimateStatus.PROPOSED:
                match next_:
                    case BatchedAuditEstimateStatus.APPROVED:
                        return True
                return False
            case BatchedAuditEstimateStatus.APPROVED:
                match next_:
                    case BatchedAuditEstimateStatus.WITHDRAWN:
                        return True
                return False
            case BatchedAuditEstimateStatus.REJECTED:
                return next_ == BatchedAuditEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedAuditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(self.drift * float(self.window_days), 2)

    def copy(self) -> BatchedAuditEstimate:
        return BatchedAuditEstimate(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            pinned=self.pinned,
            visible=self.visible,
            checksum=self.checksum,
            model_id=self.model_id,
            owner_team=self.owner_team,
            unit=self.unit,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_audit_estimate(code: str, name: str) -> BatchedAuditEstimate:
    """Starts a batched audit estimate in status proposed."""
    return BatchedAuditEstimate(
        code=code,
        name=name,
        window_days=0,
        pinned=False,
        visible=False,
        checksum="",
        model_id="",
        owner_team="",
        unit="",
        drift=0.0,
        status=BatchedAuditEstimateStatus.PROPOSED,
    )


class BatchedAuditEstimateRule(Protocol):
    """A rule a batched audit estimate must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditEstimate) -> list[str]: ...


@dataclass
class BatchedAuditEstimateCodeLengthRule:
    max_length: int

    def check(self, item: BatchedAuditEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditEstimateRequiredCodeRule:
    message: str

    def check(self, item: BatchedAuditEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditEstimatePinnedGuardRule:
    limit: int

    def check(self, item: BatchedAuditEstimate) -> list[str]:
        if item.pinned and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class BatchedAuditEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditEstimate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class BatchedAuditEstimateValidator:
    """Runs every rule of a batched audit estimate."""

    rules: list[BatchedAuditEstimateRule]

    def validate(self, item: BatchedAuditEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAuditEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_estimate_validator() -> BatchedAuditEstimateValidator:
    return BatchedAuditEstimateValidator(
        rules=[BatchedAuditEstimateCodeLengthRule(max_length=16), BatchedAuditEstimateRequiredCodeRule(message="batched audit estimate needs a value"), BatchedAuditEstimatePinnedGuardRule(limit=120), BatchedAuditEstimateDriftRangeRule(min=3.9, max=4362.4)],
    )


class BatchedAuditEstimateStore(Protocol):
    """Keeps batched audit estimates by code."""

    def find(self, code: str) -> BatchedAuditEstimate | None: ...

    def save(self, item: BatchedAuditEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditEstimate]: ...


@dataclass
class MemoryBatchedAuditEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditEstimate]
    order: list[str]

    def find(self, code: str) -> BatchedAuditEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditEstimate) -> None:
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

    def list(self) -> list[BatchedAuditEstimate]:
        out: list[BatchedAuditEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_estimate_store() -> BatchedAuditEstimateStore:
    return MemoryBatchedAuditEstimateStore(items={}, order=[])


@dataclass
class CachedBatchedAuditEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditEstimateStore
    entries: dict[str, BatchedAuditEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditEstimate]:
        return self.inner.list()


def new_cached_batched_audit_estimate_store(
    inner: MemoryBatchedAuditEstimateStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditEstimateStore:
    return CachedBatchedAuditEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAuditEstimateQuery:
    """Selects batched audit estimates. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditEstimate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditEstimate]) -> list[BatchedAuditEstimate]:
        matched: list[BatchedAuditEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_estimates(
    store: BatchedAuditEstimateStore,
    query: BatchedAuditEstimateQuery,
) -> list[BatchedAuditEstimate]:
    return query.apply(store.list())


class BatchedAuditEstimateFactor(Protocol):
    """One step of the batched audit estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAuditEstimate, value: float) -> float: ...


@dataclass
class PercentBatchedAuditEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedAuditEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedAuditEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedAuditEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamBatchedAuditEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedAuditEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedAuditEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedAuditEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedAuditEstimateEngine:
    """Runs the batched audit estimate steps in order and keeps a trace of each."""

    steps: list[BatchedAuditEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedAuditEstimate) -> float:
        current = item.weighted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAuditEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_audit_estimate_engine() -> BatchedAuditEstimateEngine:
    return BatchedAuditEstimateEngine(
        steps=[PercentBatchedAuditEstimateAdjuster(percent=24.2), MinimumBatchedAuditEstimateAdjuster(minimum=48.9), OwnerTeamBatchedAuditEstimateAdjuster(factors={"east": 0.79, "north": 1.04}), RoundingBatchedAuditEstimateAdjuster(step=5.0)],
        trace=[],
        floor=1.8,
        ceiling=83096.6,
    )


@dataclass
class BatchedAuditEstimateView:
    """How screens and exports show a batched audit estimate."""

    code: str
    name: str
    window_days: str
    pinned_text: str
    visible: str
    checksum: str
    model_id_text: str
    owner_team: str
    unit: str
    drift: str
    status_label: str


def to_batched_audit_estimate_view(item: BatchedAuditEstimate) -> BatchedAuditEstimateView:
    return BatchedAuditEstimateView(
        code=truncate(item.code, 120),
        name=item.name,
        window_days=str(item.window_days),
        pinned_text=f"{item.pinned}",
        visible=f"{item.visible}",
        checksum=item.checksum,
        model_id_text=item.model_id,
        owner_team=item.owner_team,
        unit=item.unit,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_estimate_views(items: list[BatchedAuditEstimate]) -> list[BatchedAuditEstimateView]:
    views: list[BatchedAuditEstimateView] = []
    for item in items:
        views.append(to_batched_audit_estimate_view(item))
    return views


def sum_batched_audit_estimate_view(view: BatchedAuditEstimateView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    return float(parsed_window_days) + parsed_drift


@dataclass
class BatchedAuditEstimateDesk:
    """Moves batched audit estimates through their life cycle and keeps a journal of what it did."""

    store: BatchedAuditEstimateStore
    validator: BatchedAuditEstimateValidator
    clock: Clock
    journal: list[str]
    engine: BatchedAuditEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedAuditEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedAuditEstimateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit estimate {code} not found")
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


def new_batched_audit_estimate_desk(store: BatchedAuditEstimateStore, clock: Clock) -> BatchedAuditEstimateDesk:
    return BatchedAuditEstimateDesk(
        store=store,
        validator=default_batched_audit_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_audit_estimate_engine(),
    )


def batched_audit_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_batched_audit_estimate(score: float) -> str:
    """Names the band a batched audit estimate score falls in."""
    if score < 58.4:
        return "critical"
    if score < 69.1:
        return "high"
    if score < 71.2:
        return "elevated"
    return "watch"


def probe_batched_audit_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-audit-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_audit_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
