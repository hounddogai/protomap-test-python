"""Legacy training run targets: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.template.deployment_allocation import deployment_allocation_weight
from acme_data.domains.mlops.deployment.template.deployment_claim import DeploymentClaim
from acme_data.domains.mlops.rollback.quota.rollback_baseline import RollbackBaseline
from acme_data.domains.mlops.rollback.quota.rollback_budget import rollback_budget_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyTrainingRunTargetStatus(StrEnum):
    """Where a legacy training run target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyTrainingRunTarget:
    """A legacy training run target as the training run team keeps it."""

    code: str
    label: str
    approved: bool
    ends_at: int
    row_count: int
    expires_at: int
    contact_email: str
    summary: str
    grace_days: int
    accuracy: float
    revision: int
    status: LegacyTrainingRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunTargetStatus) -> bool:
        match self.status:
            case LegacyTrainingRunTargetStatus.DRAFT:
                return next_ == LegacyTrainingRunTargetStatus.PENDING
            case LegacyTrainingRunTargetStatus.PENDING:
                match next_:
                    case LegacyTrainingRunTargetStatus.CLOSED:
                        return True
                return False
            case LegacyTrainingRunTargetStatus.ACTIVE:
                return next_ == LegacyTrainingRunTargetStatus.SUSPENDED or next_ == LegacyTrainingRunTargetStatus.CLOSED
            case LegacyTrainingRunTargetStatus.SUSPENDED:
                match next_:
                    case LegacyTrainingRunTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTrainingRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.grace_days) + float(self.row_count), 2)

    def copy(self) -> LegacyTrainingRunTarget:
        return LegacyTrainingRunTarget(
            code=self.code,
            label=self.label,
            approved=self.approved,
            ends_at=self.ends_at,
            row_count=self.row_count,
            expires_at=self.expires_at,
            contact_email=self.contact_email,
            summary=self.summary,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_training_run_target(code: str, label: str) -> LegacyTrainingRunTarget:
    """Starts a legacy training run target in status draft."""
    return LegacyTrainingRunTarget(
        code=code,
        label=label,
        approved=False,
        ends_at=0,
        row_count=0,
        expires_at=0,
        contact_email="",
        summary="",
        grace_days=0,
        accuracy=0.0,
        revision=0,
        status=LegacyTrainingRunTargetStatus.DRAFT,
    )


class LegacyTrainingRunTargetRule(Protocol):
    """A rule a legacy training run target must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunTarget) -> list[str]: ...


@dataclass
class LegacyTrainingRunTargetSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunTarget) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunTargetCodePrefixRule:
    prefix: str

    def check(self, item: LegacyTrainingRunTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyTrainingRunTargetAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: LegacyTrainingRunTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class LegacyTrainingRunTargetRequiredLabelRule:
    message: str

    def check(self, item: LegacyTrainingRunTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunTargetValidator:
    """Runs every rule of a legacy training run target."""

    rules: list[LegacyTrainingRunTargetRule]

    def validate(self, item: LegacyTrainingRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyTrainingRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_target_validator() -> LegacyTrainingRunTargetValidator:
    return LegacyTrainingRunTargetValidator(
        rules=[LegacyTrainingRunTargetSummaryLengthRule(max_length=1000), LegacyTrainingRunTargetCodePrefixRule(prefix="OPS"), LegacyTrainingRunTargetAllowedSummaryRule(allowed=["legacy", "default", "seasonal"]), LegacyTrainingRunTargetRequiredLabelRule(message="legacy training run target needs an entry")],
    )


class LegacyTrainingRunTargetStore(Protocol):
    """Keeps legacy training run targets by code."""

    def find(self, code: str) -> LegacyTrainingRunTarget | None: ...

    def save(self, item: LegacyTrainingRunTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTrainingRunTarget]: ...


@dataclass
class MemoryLegacyTrainingRunTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTrainingRunTarget]
    order: list[str]

    def find(self, code: str) -> LegacyTrainingRunTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTrainingRunTarget) -> None:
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

    def list(self) -> list[LegacyTrainingRunTarget]:
        out: list[LegacyTrainingRunTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_training_run_target_store() -> LegacyTrainingRunTargetStore:
    return MemoryLegacyTrainingRunTargetStore(items={}, order=[])


@dataclass
class CachedLegacyTrainingRunTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTrainingRunTargetStore
    entries: dict[str, LegacyTrainingRunTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTrainingRunTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTrainingRunTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTrainingRunTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTrainingRunTarget]:
        return self.inner.list()


def new_cached_legacy_training_run_target_store(
    inner: MemoryLegacyTrainingRunTargetStore,
    ttl: int,
    clock: Clock,
) -> LegacyTrainingRunTargetStore:
    return CachedLegacyTrainingRunTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTrainingRunTargetQuery:
    """Selects legacy training run targets. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTrainingRunTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTrainingRunTarget]) -> list[LegacyTrainingRunTarget]:
        matched: list[LegacyTrainingRunTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_training_run_targets(
    store: LegacyTrainingRunTargetStore,
    query: LegacyTrainingRunTargetQuery,
) -> list[LegacyTrainingRunTarget]:
    return query.apply(store.list())


class LegacyTrainingRunTargetFactor(Protocol):
    """One step of the legacy training run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTrainingRunTarget, value: float) -> float: ...


@dataclass
class TieredLegacyTrainingRunTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyTrainingRunTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyTrainingRunTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyTrainingRunTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLegacyTrainingRunTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyTrainingRunTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyTrainingRunTargetEngine:
    """Runs the legacy training run target steps in order and keeps a trace of each."""

    steps: list[LegacyTrainingRunTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyTrainingRunTarget) -> float:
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

    def evaluate_all(self, items: list[LegacyTrainingRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_training_run_target_engine(flags: Registry) -> LegacyTrainingRunTargetEngine:
    return LegacyTrainingRunTargetEngine(
        steps=[TieredLegacyTrainingRunTargetAdjuster(bounds=[3943.0, 4418.0, 5538.0, 7234.0], rates=[1.16, 1.13, 0.83, 1.02]), CapLegacyTrainingRunTargetAdjuster(cap=30737.0), FlaggedLegacyTrainingRunTargetAdjuster(flags=flags, flag="legacy-training-run-target-strict", percent=-5.1)],
        trace=[],
        floor=2.1,
        ceiling=32569.5,
    )


@dataclass
class LegacyTrainingRunTargetView:
    """How screens and exports show a legacy training run target."""

    code_text: str
    label: str
    approved: str
    ends_at: str
    row_count: str
    expires_at: str
    contact_email_text: str
    summary: str
    grace_days_text: str
    accuracy: str
    revision_text: str
    status_label: str


def to_legacy_training_run_target_view(item: LegacyTrainingRunTarget) -> LegacyTrainingRunTargetView:
    return LegacyTrainingRunTargetView(
        code_text=item.code,
        label=truncate(item.label, 64),
        approved=f"{item.approved}",
        ends_at=str(item.ends_at),
        row_count=str(item.row_count),
        expires_at=str(item.expires_at),
        contact_email_text=item.contact_email,
        summary=item.summary,
        grace_days_text=str(item.grace_days),
        accuracy=format(item.accuracy, ".2f"),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_training_run_target_views(items: list[LegacyTrainingRunTarget]) -> list[LegacyTrainingRunTargetView]:
    views: list[LegacyTrainingRunTargetView] = []
    for item in items:
        views.append(to_legacy_training_run_target_view(item))
    return views


def sum_legacy_training_run_target_view(view: LegacyTrainingRunTargetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_row_count = int(view.row_count)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_ends_at) + float(parsed_row_count) + float(parsed_expires_at)


@dataclass
class LegacyTrainingRunTargetReport:
    """Totals of legacy training run targets by label."""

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


def build_legacy_training_run_target_report(
    title: str,
    items: list[LegacyTrainingRunTarget],
    clock: Clock,
) -> LegacyTrainingRunTargetReport:
    groups: dict[str, list[LegacyTrainingRunTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyTrainingRunTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LegacyTrainingRunTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_training_run_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_legacy_training_run_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-training-run-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_training_run_target_code(code: str) -> str:
    """Puts a legacy training run target code in its canonical LTRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTRT-"):
        return clean
    return f"LTRT-{clean.replace(' ', '-')}"


def summarize_deployment_claims_for_target(items: list[DeploymentClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_legacy_training_run_targets_from_claim(items: list[DeploymentClaim]) -> list[LegacyTrainingRunTarget]:
    out: list[LegacyTrainingRunTarget] = []
    for item in items:
        derived = new_legacy_training_run_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_legacy_training_run_target(item: LegacyTrainingRunTarget) -> float:
    return deployment_allocation_weight(8, True)


def summarize_rollback_baselines_for_target(items: list[RollbackBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_training_run_targets_from_baseline(
    items: list[RollbackBaseline],
) -> list[LegacyTrainingRunTarget]:
    out: list[LegacyTrainingRunTarget] = []
    for item in items:
        derived = new_legacy_training_run_target(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_legacy_training_run_target(item: LegacyTrainingRunTarget) -> float:
    return rollback_budget_weight(2, True)
