"""Capped cache entry allocations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedCacheEntryAllocationStatus(StrEnum):
    """Where a capped cache entry allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedCacheEntryAllocation:
    """One capped cache entry allocation, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    archived: bool
    currency: str
    schema_version: int
    ceiling: float
    batch_size: int
    status: CappedCacheEntryAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCacheEntryAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedCacheEntryAllocationStatus) -> bool:
        match self.status:
            case CappedCacheEntryAllocationStatus.NEW:
                return next_ == CappedCacheEntryAllocationStatus.DONE
            case CappedCacheEntryAllocationStatus.QUEUED:
                return next_ == CappedCacheEntryAllocationStatus.RUNNING or next_ == CappedCacheEntryAllocationStatus.DONE
            case CappedCacheEntryAllocationStatus.RUNNING:
                match next_:
                    case CappedCacheEntryAllocationStatus.DONE | CappedCacheEntryAllocationStatus.FAILED:
                        return True
                return False
            case CappedCacheEntryAllocationStatus.DONE:
                match next_:
                    case CappedCacheEntryAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCacheEntryAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cache entry allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(float(self.batch_size) - float(self.schema_version), 2)

    def copy(self) -> CappedCacheEntryAllocation:
        return CappedCacheEntryAllocation(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            archived=self.archived,
            currency=self.currency,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_cache_entry_allocation(code: str, label: str) -> CappedCacheEntryAllocation:
    """Starts a capped cache entry allocation in status new."""
    return CappedCacheEntryAllocation(
        code=code,
        label=label,
        owner_team="",
        archived=False,
        currency="",
        schema_version=0,
        ceiling=0.0,
        batch_size=0,
        status=CappedCacheEntryAllocationStatus.NEW,
    )


class CappedCacheEntryAllocationRule(Protocol):
    """A rule a capped cache entry allocation must pass. Check returns its problems, or none."""

    def check(self, item: CappedCacheEntryAllocation) -> list[str]: ...


@dataclass
class CappedCacheEntryAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedCacheEntryAllocation) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCacheEntryAllocationRequiredCodeRule:
    message: str

    def check(self, item: CappedCacheEntryAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntryAllocationCodePrefixRule:
    prefix: str

    def check(self, item: CappedCacheEntryAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCacheEntryAllocationOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CappedCacheEntryAllocation) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCacheEntryAllocationRequiredCurrencyRule:
    message: str

    def check(self, item: CappedCacheEntryAllocation) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntryAllocationSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedCacheEntryAllocation) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CappedCacheEntryAllocationValidator:
    """Runs every rule of a capped cache entry allocation."""

    rules: list[CappedCacheEntryAllocationRule]

    def validate(self, item: CappedCacheEntryAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCacheEntryAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCacheEntryAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cache_entry_allocation_validator() -> CappedCacheEntryAllocationValidator:
    return CappedCacheEntryAllocationValidator(
        rules=[CappedCacheEntryAllocationBatchSizeRangeRule(min=16, max=120), CappedCacheEntryAllocationRequiredCodeRule(message="capped cache entry allocation needs a value"), CappedCacheEntryAllocationCodePrefixRule(prefix="Q"), CappedCacheEntryAllocationOwnerTeamLengthRule(max_length=86400), CappedCacheEntryAllocationRequiredCurrencyRule(message="capped cache entry allocation needs this field"), CappedCacheEntryAllocationSchemaVersionRangeRule(min=255, max=1000)],
    )


class CappedCacheEntryAllocationModifier(Protocol):
    """One step of the capped cache entry allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCacheEntryAllocation, value: float) -> float: ...


@dataclass
class RoundingCappedCacheEntryAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCacheEntryAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCappedCacheEntryAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCacheEntryAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedCacheEntryAllocationCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: CappedCacheEntryAllocation, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class CappedCacheEntryAllocationEngine:
    """Runs the capped cache entry allocation steps in order and keeps a trace of each."""

    steps: list[CappedCacheEntryAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedCacheEntryAllocation) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[CappedCacheEntryAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_cache_entry_allocation_engine() -> CappedCacheEntryAllocationEngine:
    return CappedCacheEntryAllocationEngine(
        steps=[RoundingCappedCacheEntryAllocationAdjuster(step=0.5), MinimumCappedCacheEntryAllocationAdjuster(minimum=27.0), CappedCacheEntryAllocationCeilingOffsetAdjuster(weight=1.8)],
        trace=[],
        floor=0.8,
        ceiling=73611.7,
    )


@dataclass
class CappedCacheEntryAllocationView:
    """How screens and exports show a capped cache entry allocation."""

    code: str
    label: str
    owner_team: str
    archived: str
    currency: str
    schema_version: str
    ceiling_text: str
    batch_size: str
    status_label: str


def to_capped_cache_entry_allocation_view(item: CappedCacheEntryAllocation) -> CappedCacheEntryAllocationView:
    return CappedCacheEntryAllocationView(
        code=item.code,
        label=truncate(item.label, 40),
        owner_team=item.owner_team,
        archived=f"{item.archived}",
        currency=item.currency,
        schema_version=str(item.schema_version),
        ceiling_text=format(item.ceiling, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_capped_cache_entry_allocation_views(
    items: list[CappedCacheEntryAllocation],
) -> list[CappedCacheEntryAllocationView]:
    views: list[CappedCacheEntryAllocationView] = []
    for item in items:
        views.append(to_capped_cache_entry_allocation_view(item))
    return views


def sum_capped_cache_entry_allocation_view(view: CappedCacheEntryAllocationView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ceiling = float(view.ceiling_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_schema_version) + parsed_ceiling + float(parsed_batch_size)


def normalize_capped_cache_entry_allocation_code(code: str) -> str:
    """Puts a capped cache entry allocation code in its canonical CCEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCEA-"):
        return clean
    return f"CCEA-{clean.replace(' ', '-')}"


def capped_cache_entry_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_cache_entry_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cache-entry-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_cache_entry_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
