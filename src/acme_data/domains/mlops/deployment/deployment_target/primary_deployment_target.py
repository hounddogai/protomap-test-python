"""Primary deployment targets: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.pending_run_adjustment.capped_training_run_adjustment import (
    CappedTrainingRunAdjustment,
)
from acme_data.domains.mlops.training_run.pending_run_adjustment.default_training_run_request import (
    normalize_default_training_run_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDeploymentTargetStatus(StrEnum):
    """Where a primary deployment target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryDeploymentTarget:
    """A primary deployment target as the deployment team keeps it."""

    code: str
    label: str
    watermark: int
    batch_size: int
    currency: str
    row_count: int
    status: PrimaryDeploymentTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDeploymentTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDeploymentTargetStatus) -> bool:
        match self.status:
            case PrimaryDeploymentTargetStatus.OPEN:
                return next_ == PrimaryDeploymentTargetStatus.REOPENED
            case PrimaryDeploymentTargetStatus.IN_REVIEW:
                match next_:
                    case PrimaryDeploymentTargetStatus.ARCHIVED:
                        return True
                return False
            case PrimaryDeploymentTargetStatus.RESOLVED:
                return next_ == PrimaryDeploymentTargetStatus.REOPENED
            case PrimaryDeploymentTargetStatus.REOPENED:
                return next_ == PrimaryDeploymentTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryDeploymentTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary deployment target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.watermark) + float(self.row_count), 2)

    def copy(self) -> PrimaryDeploymentTarget:
        return PrimaryDeploymentTarget(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            batch_size=self.batch_size,
            currency=self.currency,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_deployment_target(code: str, label: str) -> PrimaryDeploymentTarget:
    """Starts a primary deployment target in status open."""
    return PrimaryDeploymentTarget(
        code=code,
        label=label,
        watermark=0,
        batch_size=0,
        currency="",
        row_count=0,
        status=PrimaryDeploymentTargetStatus.OPEN,
    )


class PrimaryDeploymentTargetRule(Protocol):
    """A rule a primary deployment target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDeploymentTarget) -> list[str]: ...


@dataclass
class PrimaryDeploymentTargetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDeploymentTarget) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDeploymentTargetCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDeploymentTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDeploymentTargetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDeploymentTarget) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDeploymentTargetValidator:
    """Runs every rule of a primary deployment target."""

    rules: list[PrimaryDeploymentTargetRule]

    def validate(self, item: PrimaryDeploymentTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDeploymentTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDeploymentTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_deployment_target_validator() -> PrimaryDeploymentTargetValidator:
    return PrimaryDeploymentTargetValidator(
        rules=[PrimaryDeploymentTargetWatermarkRangeRule(min=16, max=120), PrimaryDeploymentTargetCodePrefixRule(prefix="ACM"), PrimaryDeploymentTargetRowCountRangeRule(min=64, max=86400)],
    )


class PrimaryDeploymentTargetStore(Protocol):
    """Keeps primary deployment targets by code."""

    def find(self, code: str) -> PrimaryDeploymentTarget | None: ...

    def save(self, item: PrimaryDeploymentTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDeploymentTarget]: ...


@dataclass
class MemoryPrimaryDeploymentTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDeploymentTarget]
    order: list[str]

    def find(self, code: str) -> PrimaryDeploymentTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDeploymentTarget) -> None:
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

    def list(self) -> list[PrimaryDeploymentTarget]:
        out: list[PrimaryDeploymentTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_deployment_target_store() -> PrimaryDeploymentTargetStore:
    return MemoryPrimaryDeploymentTargetStore(items={}, order=[])


@dataclass
class CachedPrimaryDeploymentTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDeploymentTargetStore
    entries: dict[str, PrimaryDeploymentTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDeploymentTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDeploymentTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDeploymentTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDeploymentTarget]:
        return self.inner.list()


def new_cached_primary_deployment_target_store(
    inner: MemoryPrimaryDeploymentTargetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDeploymentTargetStore:
    return CachedPrimaryDeploymentTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDeploymentTargetQuery:
    """Selects primary deployment targets. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDeploymentTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDeploymentTarget]) -> list[PrimaryDeploymentTarget]:
        matched: list[PrimaryDeploymentTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_deployment_targets(
    store: PrimaryDeploymentTargetStore,
    query: PrimaryDeploymentTargetQuery,
) -> list[PrimaryDeploymentTarget]:
    return query.apply(store.list())


class PrimaryDeploymentTargetModifier(Protocol):
    """One step of the primary deployment target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDeploymentTarget, value: float) -> float: ...


@dataclass
class MinimumPrimaryDeploymentTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryDeploymentTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryDeploymentTargetRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: PrimaryDeploymentTarget, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class LabelPrimaryDeploymentTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryDeploymentTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryDeploymentTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDeploymentTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryDeploymentTargetEngine:
    """Runs the primary deployment target steps in order and keeps a trace of each."""

    steps: list[PrimaryDeploymentTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryDeploymentTarget) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[PrimaryDeploymentTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_deployment_target_engine(flags: Registry) -> PrimaryDeploymentTargetEngine:
    return PrimaryDeploymentTargetEngine(
        steps=[MinimumPrimaryDeploymentTargetAdjuster(minimum=25.7), PrimaryDeploymentTargetRowCountOffsetAdjuster(weight=1.58), LabelPrimaryDeploymentTargetAdjuster(factors={"online": 1.23, "west": 1.23, "south": 1.08}), FlaggedPrimaryDeploymentTargetAdjuster(flags=flags, flag="primary-deployment-target-seasonal", percent=7.2)],
        trace=[],
        floor=2.1,
        ceiling=78330.2,
    )


@dataclass
class PrimaryDeploymentTargetView:
    """How screens and exports show a primary deployment target."""

    code: str
    label: str
    watermark_text: str
    batch_size: str
    currency_text: str
    row_count: str
    status_label: str


def to_primary_deployment_target_view(item: PrimaryDeploymentTarget) -> PrimaryDeploymentTargetView:
    return PrimaryDeploymentTargetView(
        code=item.code,
        label=truncate(item.label, 80),
        watermark_text=str(item.watermark),
        batch_size=str(item.batch_size),
        currency_text=item.currency,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_primary_deployment_target_views(items: list[PrimaryDeploymentTarget]) -> list[PrimaryDeploymentTargetView]:
    views: list[PrimaryDeploymentTargetView] = []
    for item in items:
        views.append(to_primary_deployment_target_view(item))
    return views


def sum_primary_deployment_target_view(view: PrimaryDeploymentTargetView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_batch_size = int(view.batch_size)
    parsed_row_count = int(view.row_count)
    return float(parsed_watermark) + float(parsed_batch_size) + float(parsed_row_count)


@dataclass
class PrimaryDeploymentTargetReport:
    """Totals of primary deployment targets by label."""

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


def build_primary_deployment_target_report(
    title: str,
    items: list[PrimaryDeploymentTarget],
    clock: Clock,
) -> PrimaryDeploymentTargetReport:
    groups: dict[str, list[PrimaryDeploymentTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDeploymentTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PrimaryDeploymentTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_deployment_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_primary_deployment_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-deployment-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_deployment_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_deployment_target_code(code: str) -> str:
    """Puts a primary deployment target code in its canonical PDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDT-"):
        return clean
    return f"PDT-{clean.replace(' ', '-')}"


def summarize_capped_training_run_adjustments_for_target(
    items: list[CappedTrainingRunAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_primary_deployment_targets_from_adjustment(
    items: list[CappedTrainingRunAdjustment],
) -> list[PrimaryDeploymentTarget]:
    out: list[PrimaryDeploymentTarget] = []
    for item in items:
        derived = new_primary_deployment_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_primary_deployment_target(item: PrimaryDeploymentTarget) -> str:
    return normalize_default_training_run_request_code(item.code)
