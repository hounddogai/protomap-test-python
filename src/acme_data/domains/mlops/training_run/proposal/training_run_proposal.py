"""Training run proposals: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.proposal.shadow_forecast import ShadowForecast
from acme_data.domains.mlops.shadow.proposal.shadow_proposal import classify_shadow_proposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunProposalStatus(StrEnum):
    """Where a training run proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TrainingRunProposal:
    """A training run proposal as the training run team keeps it."""

    code: str
    label: str
    priority: int
    owner_id: str
    ends_at: int
    minimum: float
    drift: float
    status: TrainingRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunProposalStatus) -> bool:
        match self.status:
            case TrainingRunProposalStatus.REQUESTED:
                match next_:
                    case TrainingRunProposalStatus.REVOKED | TrainingRunProposalStatus.EXPIRED:
                        return True
                return False
            case TrainingRunProposalStatus.GRANTED:
                match next_:
                    case TrainingRunProposalStatus.REVOKED | TrainingRunProposalStatus.EXPIRED:
                        return True
                return False
            case TrainingRunProposalStatus.REVOKED:
                return next_ == TrainingRunProposalStatus.EXPIRED
        return False

    def move_to(self, next_: TrainingRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'training run proposal'} {self.code}"

    def projected_value(self) -> float:
        return round(self.drift - self.minimum, 2)

    def copy(self) -> TrainingRunProposal:
        return TrainingRunProposal(
            code=self.code,
            label=self.label,
            priority=self.priority,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            minimum=self.minimum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_training_run_proposal(code: str, label: str) -> TrainingRunProposal:
    """Starts a training run proposal in status requested."""
    return TrainingRunProposal(
        code=code,
        label=label,
        priority=0,
        owner_id="",
        ends_at=0,
        minimum=0.0,
        drift=0.0,
        status=TrainingRunProposalStatus.REQUESTED,
    )


class TrainingRunProposalRule(Protocol):
    """A rule a training run proposal must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunProposal) -> list[str]: ...


@dataclass
class TrainingRunProposalLabelLengthRule:
    max_length: int

    def check(self, item: TrainingRunProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunProposalPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunProposal) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunProposalRequiredOwnerIdRule:
    message: str

    def check(self, item: TrainingRunProposal) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunProposalEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunProposal) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunProposalValidator:
    """Runs every rule of a training run proposal."""

    rules: list[TrainingRunProposalRule]

    def validate(self, item: TrainingRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_proposal_validator() -> TrainingRunProposalValidator:
    return TrainingRunProposalValidator(
        rules=[TrainingRunProposalLabelLengthRule(max_length=3600), TrainingRunProposalPriorityRangeRule(min=255, max=1000), TrainingRunProposalRequiredOwnerIdRule(message="training run proposal needs an entry"), TrainingRunProposalEndsAtRangeRule(min=120, max=1000)],
    )


class TrainingRunProposalStore(Protocol):
    """Keeps training run proposals by code."""

    def find(self, code: str) -> TrainingRunProposal | None: ...

    def save(self, item: TrainingRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunProposal]: ...


@dataclass
class MemoryTrainingRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunProposal]
    order: list[str]

    def find(self, code: str) -> TrainingRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunProposal) -> None:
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

    def list(self) -> list[TrainingRunProposal]:
        out: list[TrainingRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_proposal_store() -> TrainingRunProposalStore:
    return MemoryTrainingRunProposalStore(items={}, order=[])


@dataclass
class CachedTrainingRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunProposalStore
    entries: dict[str, TrainingRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunProposal]:
        return self.inner.list()


def new_cached_training_run_proposal_store(
    inner: MemoryTrainingRunProposalStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunProposalStore:
    return CachedTrainingRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunProposalQuery:
    """Selects training run proposals. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunProposal]) -> list[TrainingRunProposal]:
        matched: list[TrainingRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_proposals(
    store: TrainingRunProposalStore,
    query: TrainingRunProposalQuery,
) -> list[TrainingRunProposal]:
    return query.apply(store.list())


class TrainingRunProposalStep(Protocol):
    """One step of the training run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunProposal, value: float) -> float: ...


@dataclass
class TrainingRunProposalEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: TrainingRunProposal, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumTrainingRunProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTrainingRunProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTrainingRunProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTrainingRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TrainingRunProposalEngine:
    """Runs the training run proposal steps in order and keeps a trace of each."""

    steps: list[TrainingRunProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunProposal) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_proposal_engine(flags: Registry) -> TrainingRunProposalEngine:
    return TrainingRunProposalEngine(
        steps=[TrainingRunProposalEndsAtOffsetAdjuster(weight=1.19), MinimumTrainingRunProposalAdjuster(minimum=37.9), FlaggedTrainingRunProposalAdjuster(flags=flags, flag="training-run-proposal-regional", percent=-4.8), PercentTrainingRunProposalAdjuster(percent=18.2), RoundingTrainingRunProposalAdjuster(step=0.1)],
        trace=[],
        floor=0.0,
        ceiling=67463.3,
    )


@dataclass
class TrainingRunProposalReport:
    """Totals of training run proposals by label."""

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


def build_training_run_proposal_report(
    title: str,
    items: list[TrainingRunProposal],
    clock: Clock,
) -> TrainingRunProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunProposalManager:
    """Moves training run proposals through their life cycle and keeps a journal of what it did."""

    store: TrainingRunProposalStore
    validator: TrainingRunProposalValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_training_run_proposal_manager(
    store: TrainingRunProposalStore,
    clock: Clock,
    flags: Registry,
) -> TrainingRunProposalManager:
    return TrainingRunProposalManager(
        store=store,
        validator=default_training_run_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_proposal_engine(flags),
    )


def merge_training_run_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_training_run_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_training_run_proposal(score: float) -> str:
    """Names the band a training run proposal score falls in."""
    if score < 2.2:
        return "ok"
    if score < 64.6:
        return "high"
    if score < 70.8:
        return "medium"
    if score < 73.7:
        return "watch"
    return "minimal"


def summarize_shadow_forecasts_for_proposal(items: list[ShadowForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_training_run_proposals_from_forecast(items: list[ShadowForecast]) -> list[TrainingRunProposal]:
    out: list[TrainingRunProposal] = []
    for item in items:
        derived = new_training_run_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_training_run_proposal(item: TrainingRunProposal) -> str:
    return classify_shadow_proposal(item.projected_value())
