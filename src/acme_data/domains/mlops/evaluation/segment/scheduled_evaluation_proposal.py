"""Scheduled evaluation proposals: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_manifest import (
    PrimaryTrainingRunManifest,
)
from acme_data.domains.mlops.training_run.pending_run_manifest.seasonal_training_run_manifest import (
    normalize_seasonal_training_run_manifest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationProposalStatus(StrEnum):
    """Where a scheduled evaluation proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledEvaluationProposal:
    """A scheduled evaluation proposal as the evaluation team keeps it."""

    code: str
    title: str
    active: bool
    minimum: float
    watermark: int
    status: ScheduledEvaluationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationProposalStatus) -> bool:
        match self.status:
            case ScheduledEvaluationProposalStatus.REQUESTED:
                return next_ == ScheduledEvaluationProposalStatus.REVOKED or next_ == ScheduledEvaluationProposalStatus.EXPIRED
            case ScheduledEvaluationProposalStatus.GRANTED:
                match next_:
                    case ScheduledEvaluationProposalStatus.REVOKED | ScheduledEvaluationProposalStatus.EXPIRED:
                        return True
                return False
            case ScheduledEvaluationProposalStatus.REVOKED:
                match next_:
                    case ScheduledEvaluationProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(self.minimum * float(self.watermark), 2)

    def copy(self) -> ScheduledEvaluationProposal:
        return ScheduledEvaluationProposal(
            code=self.code,
            title=self.title,
            active=self.active,
            minimum=self.minimum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_evaluation_proposal(code: str, title: str) -> ScheduledEvaluationProposal:
    """Starts a scheduled evaluation proposal in status requested."""
    return ScheduledEvaluationProposal(
        code=code,
        title=title,
        active=False,
        minimum=0.0,
        watermark=0,
        status=ScheduledEvaluationProposalStatus.REQUESTED,
    )


class ScheduledEvaluationProposalRule(Protocol):
    """A rule a scheduled evaluation proposal must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationProposal) -> list[str]: ...


@dataclass
class ScheduledEvaluationProposalCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationProposalRequiredCodeRule:
    message: str

    def check(self, item: ScheduledEvaluationProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ScheduledEvaluationProposalActiveGuardRule:
    limit: float

    def check(self, item: ScheduledEvaluationProposal) -> list[str]:
        if item.active and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while active"]
        return []


@dataclass
class ScheduledEvaluationProposalRequiredTitleRule:
    message: str

    def check(self, item: ScheduledEvaluationProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationProposalValidator:
    """Runs every rule of a scheduled evaluation proposal."""

    rules: list[ScheduledEvaluationProposalRule]

    def validate(self, item: ScheduledEvaluationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledEvaluationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_proposal_validator() -> ScheduledEvaluationProposalValidator:
    return ScheduledEvaluationProposalValidator(
        rules=[ScheduledEvaluationProposalCodeLengthRule(max_length=3600), ScheduledEvaluationProposalRequiredCodeRule(message="scheduled evaluation proposal needs an entry"), ScheduledEvaluationProposalAllowedCodeRule(allowed=["legacy", "scheduled", "rolling"]), ScheduledEvaluationProposalActiveGuardRule(limit=2.8), ScheduledEvaluationProposalRequiredTitleRule(message="scheduled evaluation proposal needs an entry")],
    )


class ScheduledEvaluationProposalStore(Protocol):
    """Keeps scheduled evaluation proposals by code."""

    def find(self, code: str) -> ScheduledEvaluationProposal | None: ...

    def save(self, item: ScheduledEvaluationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationProposal]: ...


@dataclass
class MemoryScheduledEvaluationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationProposal]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationProposal) -> None:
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

    def list(self) -> list[ScheduledEvaluationProposal]:
        out: list[ScheduledEvaluationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_proposal_store() -> ScheduledEvaluationProposalStore:
    return MemoryScheduledEvaluationProposalStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationProposalStore
    entries: dict[str, ScheduledEvaluationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationProposal]:
        return self.inner.list()


def new_cached_scheduled_evaluation_proposal_store(
    inner: MemoryScheduledEvaluationProposalStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationProposalStore:
    return CachedScheduledEvaluationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationProposalQuery:
    """Selects scheduled evaluation proposals. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationProposal]) -> list[ScheduledEvaluationProposal]:
        matched: list[ScheduledEvaluationProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_proposals(
    store: ScheduledEvaluationProposalStore,
    query: ScheduledEvaluationProposalQuery,
) -> list[ScheduledEvaluationProposal]:
    return query.apply(store.list())


class ScheduledEvaluationProposalFactor(Protocol):
    """One step of the scheduled evaluation proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledEvaluationProposal, value: float) -> float: ...


@dataclass
class FlaggedScheduledEvaluationProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledEvaluationProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledEvaluationProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledEvaluationProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledEvaluationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledEvaluationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledEvaluationProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledEvaluationProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledEvaluationProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledEvaluationProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledEvaluationProposalEngine:
    """Runs the scheduled evaluation proposal steps in order and keeps a trace of each."""

    steps: list[ScheduledEvaluationProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledEvaluationProposal) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ScheduledEvaluationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_evaluation_proposal_engine(flags: Registry) -> ScheduledEvaluationProposalEngine:
    return ScheduledEvaluationProposalEngine(
        steps=[FlaggedScheduledEvaluationProposalAdjuster(flags=flags, flag="scheduled-evaluation-proposal-batched", percent=9.9), MinimumScheduledEvaluationProposalAdjuster(minimum=0.9), PercentScheduledEvaluationProposalAdjuster(percent=-20.1), TieredScheduledEvaluationProposalAdjuster(bounds=[2131.0, 3004.0], rates=[0.95, 0.83]), CapScheduledEvaluationProposalAdjuster(cap=38161.0)],
        trace=[],
        floor=1.5,
        ceiling=70179.5,
    )


@dataclass
class ScheduledEvaluationProposalView:
    """How screens and exports show a scheduled evaluation proposal."""

    code_text: str
    title: str
    active_text: str
    minimum_text: str
    watermark_text: str
    status_label: str


def to_scheduled_evaluation_proposal_view(item: ScheduledEvaluationProposal) -> ScheduledEvaluationProposalView:
    return ScheduledEvaluationProposalView(
        code_text=truncate(item.code, 120),
        title=item.title,
        active_text=f"{item.active}",
        minimum_text=format(item.minimum, ".2f"),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_proposal_views(
    items: list[ScheduledEvaluationProposal],
) -> list[ScheduledEvaluationProposalView]:
    views: list[ScheduledEvaluationProposalView] = []
    for item in items:
        views.append(to_scheduled_evaluation_proposal_view(item))
    return views


def sum_scheduled_evaluation_proposal_view(view: ScheduledEvaluationProposalView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_watermark = int(view.watermark_text)
    return parsed_minimum + float(parsed_watermark)


@dataclass
class ScheduledEvaluationProposalReport:
    """Totals of scheduled evaluation proposals by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_evaluation_proposal_report(
    title: str,
    items: list[ScheduledEvaluationProposal],
    clock: Clock,
) -> ScheduledEvaluationProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledEvaluationProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_evaluation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def scheduled_evaluation_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37182.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37182.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_scheduled_evaluation_proposal(score: float) -> str:
    """Names the band a scheduled evaluation proposal score falls in."""
    if score < 15.1:
        return "watch"
    if score < 16.6:
        return "minimal"
    if score < 57.4:
        return "critical"
    return "low"


def probe_scheduled_evaluation_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-evaluation-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_training_run_manifests_for_proposal(
    items: list[PrimaryTrainingRunManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_scheduled_evaluation_proposals_from_manifest(
    items: list[PrimaryTrainingRunManifest],
) -> list[ScheduledEvaluationProposal]:
    out: list[ScheduledEvaluationProposal] = []
    for item in items:
        derived = new_scheduled_evaluation_proposal(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_scheduled_evaluation_proposal(item: ScheduledEvaluationProposal) -> str:
    return normalize_seasonal_training_run_manifest_code(item.code)
