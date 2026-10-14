"""Pending dimension policies: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.window.join_path_record import JoinPathRecord, classify_join_path_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingDimensionPolicyStatus(StrEnum):
    """Where a pending dimension policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingDimensionPolicy:
    """One pending dimension policy, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    row_count: int
    active: bool
    visible: bool
    status: PendingDimensionPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDimensionPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingDimensionPolicyStatus) -> bool:
        match self.status:
            case PendingDimensionPolicyStatus.PLANNED:
                return next_ == PendingDimensionPolicyStatus.COMPLETED or next_ == PendingDimensionPolicyStatus.CANCELLED
            case PendingDimensionPolicyStatus.SCHEDULED:
                return next_ == PendingDimensionPolicyStatus.CANCELLED
            case PendingDimensionPolicyStatus.IN_PROGRESS:
                return next_ == PendingDimensionPolicyStatus.COMPLETED
            case PendingDimensionPolicyStatus.COMPLETED:
                match next_:
                    case PendingDimensionPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDimensionPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dimension policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) * self.sample_rate, 2)

    def copy(self) -> PendingDimensionPolicy:
        return PendingDimensionPolicy(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            active=self.active,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_dimension_policy(code: str, title: str) -> PendingDimensionPolicy:
    """Starts a pending dimension policy in status planned."""
    return PendingDimensionPolicy(
        code=code,
        title=title,
        sample_rate=0.0,
        row_count=0,
        active=False,
        visible=False,
        status=PendingDimensionPolicyStatus.PLANNED,
    )


class PendingDimensionPolicyRule(Protocol):
    """A rule a pending dimension policy must pass. Check returns its problems, or none."""

    def check(self, item: PendingDimensionPolicy) -> list[str]: ...


@dataclass
class PendingDimensionPolicyCodeLengthRule:
    max_length: int

    def check(self, item: PendingDimensionPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDimensionPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingDimensionPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PendingDimensionPolicySampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingDimensionPolicy) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PendingDimensionPolicyRequiredTitleRule:
    message: str

    def check(self, item: PendingDimensionPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDimensionPolicyActiveGuardRule:
    limit: float

    def check(self, item: PendingDimensionPolicy) -> list[str]:
        if item.active and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while active"]
        return []


@dataclass
class PendingDimensionPolicyTitleLengthRule:
    max_length: int

    def check(self, item: PendingDimensionPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDimensionPolicyValidator:
    """Runs every rule of a pending dimension policy."""

    rules: list[PendingDimensionPolicyRule]

    def validate(self, item: PendingDimensionPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDimensionPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDimensionPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dimension_policy_validator() -> PendingDimensionPolicyValidator:
    return PendingDimensionPolicyValidator(
        rules=[PendingDimensionPolicyCodeLengthRule(max_length=255), PendingDimensionPolicyAllowedCodeRule(allowed=["tiered"]), PendingDimensionPolicySampleRateRangeRule(min=7.0, max=1305.5), PendingDimensionPolicyRequiredTitleRule(message="pending dimension policy needs this field"), PendingDimensionPolicyActiveGuardRule(limit=0.2), PendingDimensionPolicyTitleLengthRule(max_length=64)],
    )


class PendingDimensionPolicyStore(Protocol):
    """Keeps pending dimension policies by code."""

    def find(self, code: str) -> PendingDimensionPolicy | None: ...

    def save(self, item: PendingDimensionPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDimensionPolicy]: ...


@dataclass
class MemoryPendingDimensionPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDimensionPolicy]
    order: list[str]

    def find(self, code: str) -> PendingDimensionPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDimensionPolicy) -> None:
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

    def list(self) -> list[PendingDimensionPolicy]:
        out: list[PendingDimensionPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_dimension_policy_store() -> PendingDimensionPolicyStore:
    return MemoryPendingDimensionPolicyStore(items={}, order=[])


@dataclass
class CachedPendingDimensionPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDimensionPolicyStore
    entries: dict[str, PendingDimensionPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDimensionPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDimensionPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDimensionPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDimensionPolicy]:
        return self.inner.list()


def new_cached_pending_dimension_policy_store(
    inner: MemoryPendingDimensionPolicyStore,
    ttl: int,
    clock: Clock,
) -> PendingDimensionPolicyStore:
    return CachedPendingDimensionPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDimensionPolicyQuery:
    """Selects pending dimension policies. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDimensionPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDimensionPolicy]) -> list[PendingDimensionPolicy]:
        matched: list[PendingDimensionPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_dimension_policies(
    store: PendingDimensionPolicyStore,
    query: PendingDimensionPolicyQuery,
) -> list[PendingDimensionPolicy]:
    return query.apply(store.list())


class PendingDimensionPolicyFactor(Protocol):
    """One step of the pending dimension policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float: ...


@dataclass
class TitlePendingDimensionPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingDimensionPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingDimensionPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingDimensionPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingDimensionPolicyRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredPendingDimensionPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDimensionPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingDimensionPolicyEngine:
    """Runs the pending dimension policy steps in order and keeps a trace of each."""

    steps: list[PendingDimensionPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingDimensionPolicy) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PendingDimensionPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_dimension_policy_engine() -> PendingDimensionPolicyEngine:
    return PendingDimensionPolicyEngine(
        steps=[TitlePendingDimensionPolicyAdjuster(factors={"online": 0.93, "east": 1.1, "south": 0.85}), CapPendingDimensionPolicyAdjuster(cap=20635.0), MinimumPendingDimensionPolicyAdjuster(minimum=23.3), PercentPendingDimensionPolicyAdjuster(percent=20.6), PendingDimensionPolicyRowCountOffsetAdjuster(weight=1.78), TieredPendingDimensionPolicyAdjuster(bounds=[4270.0, 8257.0, 8739.0, 8755.0], rates=[0.94, 0.92, 0.89, 1.04])],
        trace=[],
        floor=3.5,
        ceiling=46194.2,
    )


@dataclass
class PendingDimensionPolicyView:
    """How screens and exports show a pending dimension policy."""

    code: str
    title_text: str
    sample_rate_text: str
    row_count_text: str
    active_text: str
    visible_text: str
    status_label: str


def to_pending_dimension_policy_view(item: PendingDimensionPolicy) -> PendingDimensionPolicyView:
    return PendingDimensionPolicyView(
        code=item.code,
        title_text=item.title,
        sample_rate_text=format(item.sample_rate, ".2f"),
        row_count_text=str(item.row_count),
        active_text=f"{item.active}",
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_pending_dimension_policy_views(items: list[PendingDimensionPolicy]) -> list[PendingDimensionPolicyView]:
    views: list[PendingDimensionPolicyView] = []
    for item in items:
        views.append(to_pending_dimension_policy_view(item))
    return views


def sum_pending_dimension_policy_view(view: PendingDimensionPolicyView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_row_count = int(view.row_count_text)
    return parsed_sample_rate + float(parsed_row_count)


@dataclass
class PendingDimensionPolicyDesk:
    """Moves pending dimension policies through their life cycle and keeps a journal of what it did."""

    store: PendingDimensionPolicyStore
    validator: PendingDimensionPolicyValidator
    clock: Clock
    journal: list[str]
    engine: PendingDimensionPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dimension policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDimensionPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dimension policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDimensionPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dimension policy {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_pending_dimension_policy_desk(
    store: PendingDimensionPolicyStore,
    clock: Clock,
) -> PendingDimensionPolicyDesk:
    return PendingDimensionPolicyDesk(
        store=store,
        validator=default_pending_dimension_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_dimension_policy_engine(),
    )


def probe_pending_dimension_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-dimension-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_dimension_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_dimension_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_dimension_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31065.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31065.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_join_path_records_for_policy(items: list[JoinPathRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_dimension_policies_from_record(items: list[JoinPathRecord]) -> list[PendingDimensionPolicy]:
    out: list[PendingDimensionPolicy] = []
    for item in items:
        derived = new_pending_dimension_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_pending_dimension_policy(item: PendingDimensionPolicy) -> str:
    return classify_join_path_record(item.adjusted_exposure())
