"""Regional dimension quotas: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalDimensionQuotaStatus(StrEnum):
    """Where a regional dimension quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalDimensionQuota:
    """The record of a regional dimension quota and its current status."""

    code: str
    label: str
    notes: str
    owner_team: str
    null_ratio: float
    status: RegionalDimensionQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDimensionQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalDimensionQuotaStatus) -> bool:
        match self.status:
            case RegionalDimensionQuotaStatus.PLANNED:
                return next_ == RegionalDimensionQuotaStatus.SCHEDULED or next_ == RegionalDimensionQuotaStatus.CANCELLED
            case RegionalDimensionQuotaStatus.SCHEDULED:
                match next_:
                    case RegionalDimensionQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalDimensionQuotaStatus.IN_PROGRESS:
                match next_:
                    case RegionalDimensionQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalDimensionQuotaStatus.COMPLETED:
                match next_:
                    case RegionalDimensionQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDimensionQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional dimension quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> RegionalDimensionQuota:
        return RegionalDimensionQuota(
            code=self.code,
            label=self.label,
            notes=self.notes,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_dimension_quota(code: str, label: str) -> RegionalDimensionQuota:
    """Starts a regional dimension quota in status planned."""
    return RegionalDimensionQuota(
        code=code,
        label=label,
        notes="",
        owner_team="",
        null_ratio=0.0,
        status=RegionalDimensionQuotaStatus.PLANNED,
    )


class RegionalDimensionQuotaRule(Protocol):
    """A rule a regional dimension quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDimensionQuota) -> list[str]: ...


@dataclass
class RegionalDimensionQuotaNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDimensionQuota) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDimensionQuotaRequiredLabelRule:
    message: str

    def check(self, item: RegionalDimensionQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDimensionQuotaLabelLengthRule:
    max_length: int

    def check(self, item: RegionalDimensionQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDimensionQuotaCodeLengthRule:
    max_length: int

    def check(self, item: RegionalDimensionQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDimensionQuotaNotesLengthRule:
    max_length: int

    def check(self, item: RegionalDimensionQuota) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDimensionQuotaValidator:
    """Runs every rule of a regional dimension quota."""

    rules: list[RegionalDimensionQuotaRule]

    def validate(self, item: RegionalDimensionQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalDimensionQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDimensionQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_dimension_quota_validator() -> RegionalDimensionQuotaValidator:
    return RegionalDimensionQuotaValidator(
        rules=[RegionalDimensionQuotaNullRatioRangeRule(min=3.6, max=3431.8), RegionalDimensionQuotaRequiredLabelRule(message="regional dimension quota needs this field"), RegionalDimensionQuotaLabelLengthRule(max_length=1000), RegionalDimensionQuotaCodeLengthRule(max_length=16), RegionalDimensionQuotaNotesLengthRule(max_length=32)],
    )


class RegionalDimensionQuotaStore(Protocol):
    """Keeps regional dimension quotas by code."""

    def find(self, code: str) -> RegionalDimensionQuota | None: ...

    def save(self, item: RegionalDimensionQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDimensionQuota]: ...


@dataclass
class MemoryRegionalDimensionQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDimensionQuota]
    order: list[str]

    def find(self, code: str) -> RegionalDimensionQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDimensionQuota) -> None:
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

    def list(self) -> list[RegionalDimensionQuota]:
        out: list[RegionalDimensionQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_dimension_quota_store() -> RegionalDimensionQuotaStore:
    return MemoryRegionalDimensionQuotaStore(items={}, order=[])


@dataclass
class CachedRegionalDimensionQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDimensionQuotaStore
    entries: dict[str, RegionalDimensionQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDimensionQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDimensionQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDimensionQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDimensionQuota]:
        return self.inner.list()


def new_cached_regional_dimension_quota_store(
    inner: MemoryRegionalDimensionQuotaStore,
    ttl: int,
    clock: Clock,
) -> RegionalDimensionQuotaStore:
    return CachedRegionalDimensionQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDimensionQuotaQuery:
    """Selects regional dimension quotas. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDimensionQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDimensionQuota]) -> list[RegionalDimensionQuota]:
        matched: list[RegionalDimensionQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_dimension_quotas(
    store: RegionalDimensionQuotaStore,
    query: RegionalDimensionQuotaQuery,
) -> list[RegionalDimensionQuota]:
    return query.apply(store.list())


class RegionalDimensionQuotaAdjuster(Protocol):
    """One step of the regional dimension quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDimensionQuota, value: float) -> float: ...


@dataclass
class MinimumRegionalDimensionQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalDimensionQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalDimensionQuotaNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: RegionalDimensionQuota, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedRegionalDimensionQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalDimensionQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalDimensionQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalDimensionQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalDimensionQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalDimensionQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalDimensionQuotaEngine:
    """Runs the regional dimension quota steps in order and keeps a trace of each."""

    steps: list[RegionalDimensionQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalDimensionQuota) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalDimensionQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_dimension_quota_engine(flags: Registry) -> RegionalDimensionQuotaEngine:
    return RegionalDimensionQuotaEngine(
        steps=[MinimumRegionalDimensionQuotaAdjuster(minimum=27.5), RegionalDimensionQuotaNullRatioOffsetAdjuster(weight=1.32), FlaggedRegionalDimensionQuotaAdjuster(flags=flags, flag="regional-dimension-quota-primary", percent=2.7), CapRegionalDimensionQuotaAdjuster(cap=13378.0), PercentRegionalDimensionQuotaAdjuster(percent=-20.3)],
        trace=[],
        floor=0.2,
        ceiling=66151.3,
    )


@dataclass
class RegionalDimensionQuotaView:
    """How screens and exports show a regional dimension quota."""

    code_text: str
    label: str
    notes_text: str
    owner_team: str
    null_ratio: str
    status_label: str


def to_regional_dimension_quota_view(item: RegionalDimensionQuota) -> RegionalDimensionQuotaView:
    return RegionalDimensionQuotaView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 80),
        notes_text=truncate(item.notes, 64),
        owner_team=truncate(item.owner_team, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_dimension_quota_views(items: list[RegionalDimensionQuota]) -> list[RegionalDimensionQuotaView]:
    views: list[RegionalDimensionQuotaView] = []
    for item in items:
        views.append(to_regional_dimension_quota_view(item))
    return views


def sum_regional_dimension_quota_view(view: RegionalDimensionQuotaView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


@dataclass
class RegionalDimensionQuotaService:
    """Moves regional dimension quotas through their life cycle and keeps a journal of what it did."""

    store: RegionalDimensionQuotaStore
    validator: RegionalDimensionQuotaValidator
    clock: Clock
    journal: list[str]
    engine: RegionalDimensionQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dimension quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDimensionQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dimension quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDimensionQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dimension quota {code} not found")
        result = self.engine.run(item)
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


def new_regional_dimension_quota_service(
    store: RegionalDimensionQuotaStore,
    clock: Clock,
    flags: Registry,
) -> RegionalDimensionQuotaService:
    return RegionalDimensionQuotaService(
        store=store,
        validator=default_regional_dimension_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_dimension_quota_engine(flags),
    )


def probe_regional_dimension_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-dimension-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_dimension_quota(score: float) -> str:
    """Names the band a regional dimension quota score falls in."""
    if score < 6.1:
        return "low"
    if score < 41.2:
        return "ok"
    if score < 69.1:
        return "minimal"
    return "watch"
