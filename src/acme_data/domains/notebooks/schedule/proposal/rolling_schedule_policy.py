"""Rolling schedule policies: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.override_item.cell_run_override import CellRunOverride
from acme_data.domains.notebooks.cell_run.override_item.cell_run_reservation import classify_cell_run_reservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RollingSchedulePolicyStatus(StrEnum):
    """Where a rolling schedule policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingSchedulePolicy:
    """One rolling schedule policy, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    visible: bool
    external_ref: str
    ratio: float
    checksum: str
    retries: int
    approved: bool
    status: RollingSchedulePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSchedulePolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingSchedulePolicyStatus) -> bool:
        match self.status:
            case RollingSchedulePolicyStatus.DRAFT:
                return next_ == RollingSchedulePolicyStatus.ACTIVE or next_ == RollingSchedulePolicyStatus.SUSPENDED
            case RollingSchedulePolicyStatus.PENDING:
                return next_ == RollingSchedulePolicyStatus.SUSPENDED
            case RollingSchedulePolicyStatus.ACTIVE:
                match next_:
                    case RollingSchedulePolicyStatus.SUSPENDED | RollingSchedulePolicyStatus.CLOSED:
                        return True
                return False
            case RollingSchedulePolicyStatus.SUSPENDED:
                return next_ == RollingSchedulePolicyStatus.CLOSED
        return False

    def move_to(self, next_: RollingSchedulePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling schedule policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(self.ratio + float(self.retries), 2)

    def copy(self) -> RollingSchedulePolicy:
        return RollingSchedulePolicy(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            visible=self.visible,
            external_ref=self.external_ref,
            ratio=self.ratio,
            checksum=self.checksum,
            retries=self.retries,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_schedule_policy(code: str, label: str) -> RollingSchedulePolicy:
    """Starts a rolling schedule policy in status draft."""
    return RollingSchedulePolicy(
        code=code,
        label=label,
        owner_id="",
        visible=False,
        external_ref="",
        ratio=0.0,
        checksum="",
        retries=0,
        approved=False,
        status=RollingSchedulePolicyStatus.DRAFT,
    )


class RollingSchedulePolicyRule(Protocol):
    """A rule a rolling schedule policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingSchedulePolicy) -> list[str]: ...


@dataclass
class RollingSchedulePolicyCodeLengthRule:
    max_length: int

    def check(self, item: RollingSchedulePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSchedulePolicyRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RollingSchedulePolicy) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class RollingSchedulePolicyLabelLengthRule:
    max_length: int

    def check(self, item: RollingSchedulePolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSchedulePolicyRequiredExternalRefRule:
    message: str

    def check(self, item: RollingSchedulePolicy) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSchedulePolicyVisibleGuardRule:
    limit: float

    def check(self, item: RollingSchedulePolicy) -> list[str]:
        if item.visible and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingSchedulePolicyRequiredCodeRule:
    message: str

    def check(self, item: RollingSchedulePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSchedulePolicyValidator:
    """Runs every rule of a rolling schedule policy."""

    rules: list[RollingSchedulePolicyRule]

    def validate(self, item: RollingSchedulePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSchedulePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSchedulePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_schedule_policy_validator() -> RollingSchedulePolicyValidator:
    return RollingSchedulePolicyValidator(
        rules=[RollingSchedulePolicyCodeLengthRule(max_length=1000), RollingSchedulePolicyRetriesRangeRule(min=16, max=3600), RollingSchedulePolicyLabelLengthRule(max_length=80), RollingSchedulePolicyRequiredExternalRefRule(message="rolling schedule policy needs a value"), RollingSchedulePolicyVisibleGuardRule(limit=5.5), RollingSchedulePolicyRequiredCodeRule(message="rolling schedule policy needs an entry")],
    )


class RollingSchedulePolicyStore(Protocol):
    """Keeps rolling schedule policies by code."""

    def find(self, code: str) -> RollingSchedulePolicy | None: ...

    def save(self, item: RollingSchedulePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSchedulePolicy]: ...


@dataclass
class MemoryRollingSchedulePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSchedulePolicy]
    order: list[str]

    def find(self, code: str) -> RollingSchedulePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSchedulePolicy) -> None:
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

    def list(self) -> list[RollingSchedulePolicy]:
        out: list[RollingSchedulePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_schedule_policy_store() -> RollingSchedulePolicyStore:
    return MemoryRollingSchedulePolicyStore(items={}, order=[])


@dataclass
class CachedRollingSchedulePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSchedulePolicyStore
    entries: dict[str, RollingSchedulePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSchedulePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSchedulePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSchedulePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSchedulePolicy]:
        return self.inner.list()


def new_cached_rolling_schedule_policy_store(
    inner: MemoryRollingSchedulePolicyStore,
    ttl: int,
    clock: Clock,
) -> RollingSchedulePolicyStore:
    return CachedRollingSchedulePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSchedulePolicyQuery:
    """Selects rolling schedule policies. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSchedulePolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSchedulePolicy]) -> list[RollingSchedulePolicy]:
        matched: list[RollingSchedulePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_schedule_policies(
    store: RollingSchedulePolicyStore,
    query: RollingSchedulePolicyQuery,
) -> list[RollingSchedulePolicy]:
    return query.apply(store.list())


class RollingSchedulePolicyFactor(Protocol):
    """One step of the rolling schedule policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSchedulePolicy, value: float) -> float: ...


@dataclass
class MinimumRollingSchedulePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSchedulePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelRollingSchedulePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingSchedulePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingSchedulePolicyRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RollingSchedulePolicy, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RollingSchedulePolicyEngine:
    """Runs the rolling schedule policy steps in order and keeps a trace of each."""

    steps: list[RollingSchedulePolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingSchedulePolicy) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingSchedulePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_schedule_policy_engine() -> RollingSchedulePolicyEngine:
    return RollingSchedulePolicyEngine(
        steps=[MinimumRollingSchedulePolicyAdjuster(minimum=47.4), LabelRollingSchedulePolicyAdjuster(factors={"retail": 1.0}), RollingSchedulePolicyRetriesOffsetAdjuster(weight=1.89)],
        trace=[],
        floor=0.2,
        ceiling=16715.2,
    )


@dataclass
class RollingSchedulePolicyCoordinator:
    """Moves rolling schedule policies through their life cycle and keeps a journal of what it did."""

    store: RollingSchedulePolicyStore
    validator: RollingSchedulePolicyValidator
    clock: Clock
    journal: list[str]
    engine: RollingSchedulePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schedule policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingSchedulePolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schedule policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingSchedulePolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schedule policy {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_rolling_schedule_policy_coordinator(
    store: RollingSchedulePolicyStore,
    clock: Clock,
) -> RollingSchedulePolicyCoordinator:
    return RollingSchedulePolicyCoordinator(
        store=store,
        validator=default_rolling_schedule_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_schedule_policy_engine(),
    )


def merge_rolling_schedule_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_schedule_policy_code(code: str) -> str:
    """Puts a rolling schedule policy code in its canonical RSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSP-"):
        return clean
    return f"RSP-{clean.replace(' ', '-')}"


def summarize_cell_run_overrides_for_policy(items: list[CellRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_rolling_schedule_policies_from_override(items: list[CellRunOverride]) -> list[RollingSchedulePolicy]:
    out: list[RollingSchedulePolicy] = []
    for item in items:
        derived = new_rolling_schedule_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_rolling_schedule_policy(item: RollingSchedulePolicy) -> str:
    return classify_cell_run_reservation(item.weighted_total())
