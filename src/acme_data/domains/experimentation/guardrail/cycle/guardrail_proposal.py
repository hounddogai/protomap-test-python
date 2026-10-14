"""Guardrail proposals: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.reservation.fallback_metric_reservation import (
    FallbackMetricReservation,
)
from acme_data.domains.experimentation.metric.reservation.metric_policy import metric_policy_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailProposalStatus(StrEnum):
    """Where a guardrail proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GuardrailProposal:
    """The record of a guardrail proposal and its current status."""

    code: str
    title: str
    owner_team: str
    weight: float
    model_id: str
    channel: str
    rate: float
    status: GuardrailProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GuardrailProposalStatus) -> bool:
        match self.status:
            case GuardrailProposalStatus.NEW:
                return next_ == GuardrailProposalStatus.DONE
            case GuardrailProposalStatus.QUEUED:
                return next_ == GuardrailProposalStatus.RUNNING or next_ == GuardrailProposalStatus.DONE
            case GuardrailProposalStatus.RUNNING:
                return next_ == GuardrailProposalStatus.DONE
            case GuardrailProposalStatus.DONE:
                return next_ == GuardrailProposalStatus.FAILED
        return False

    def move_to(self, next_: GuardrailProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.weight + self.rate, 2)

    def copy(self) -> GuardrailProposal:
        return GuardrailProposal(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            weight=self.weight,
            model_id=self.model_id,
            channel=self.channel,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_guardrail_proposal(code: str, title: str) -> GuardrailProposal:
    """Starts a guardrail proposal in status new."""
    return GuardrailProposal(
        code=code,
        title=title,
        owner_team="",
        weight=0.0,
        model_id="",
        channel="",
        rate=0.0,
        status=GuardrailProposalStatus.NEW,
    )


class GuardrailProposalRule(Protocol):
    """A rule a guardrail proposal must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailProposal) -> list[str]: ...


@dataclass
class GuardrailProposalRequiredCodeRule:
    message: str

    def check(self, item: GuardrailProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailProposalWeightRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailProposal) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailProposalRateRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailProposal) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailProposalValidator:
    """Runs every rule of a guardrail proposal."""

    rules: list[GuardrailProposalRule]

    def validate(self, item: GuardrailProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_proposal_validator() -> GuardrailProposalValidator:
    return GuardrailProposalValidator(
        rules=[GuardrailProposalRequiredCodeRule(message="guardrail proposal needs a value"), GuardrailProposalWeightRangeRule(min=9.2, max=928.4), GuardrailProposalRateRangeRule(min=1.2, max=2214.6)],
    )


class GuardrailProposalStore(Protocol):
    """Keeps guardrail proposals by code."""

    def find(self, code: str) -> GuardrailProposal | None: ...

    def save(self, item: GuardrailProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailProposal]: ...


@dataclass
class MemoryGuardrailProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailProposal]
    order: list[str]

    def find(self, code: str) -> GuardrailProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailProposal) -> None:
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

    def list(self) -> list[GuardrailProposal]:
        out: list[GuardrailProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_proposal_store() -> GuardrailProposalStore:
    return MemoryGuardrailProposalStore(items={}, order=[])


@dataclass
class CachedGuardrailProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailProposalStore
    entries: dict[str, GuardrailProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailProposal]:
        return self.inner.list()


def new_cached_guardrail_proposal_store(
    inner: MemoryGuardrailProposalStore,
    ttl: int,
    clock: Clock,
) -> GuardrailProposalStore:
    return CachedGuardrailProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailProposalQuery:
    """Selects guardrail proposals. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailProposal]) -> list[GuardrailProposal]:
        matched: list[GuardrailProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_proposals(
    store: GuardrailProposalStore,
    query: GuardrailProposalQuery,
) -> list[GuardrailProposal]:
    return query.apply(store.list())


class GuardrailProposalFactor(Protocol):
    """One step of the guardrail proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailProposal, value: float) -> float: ...


@dataclass
class MinimumGuardrailProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGuardrailProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGuardrailProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGuardrailProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGuardrailProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailProposalEngine:
    """Runs the guardrail proposal steps in order and keeps a trace of each."""

    steps: list[GuardrailProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailProposal) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[GuardrailProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_proposal_engine(flags: Registry) -> GuardrailProposalEngine:
    return GuardrailProposalEngine(
        steps=[MinimumGuardrailProposalAdjuster(minimum=9.8), TieredGuardrailProposalAdjuster(bounds=[7160.0, 8919.0], rates=[1.19, 1.13]), PercentGuardrailProposalAdjuster(percent=7.0), CapGuardrailProposalAdjuster(cap=7718.0), FlaggedGuardrailProposalAdjuster(flags=flags, flag="guardrail-proposal-scheduled", percent=-1.4)],
        trace=[],
        floor=4.3,
        ceiling=85398.3,
    )


@dataclass
class GuardrailProposalReport:
    """Totals of guardrail proposals by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_guardrail_proposal_report(
    title: str,
    items: list[GuardrailProposal],
    clock: Clock,
) -> GuardrailProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailProposalService:
    """Moves guardrail proposals through their life cycle and keeps a journal of what it did."""

    store: GuardrailProposalStore
    validator: GuardrailProposalValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail proposal {code} not found")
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


def new_guardrail_proposal_service(
    store: GuardrailProposalStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailProposalService:
    return GuardrailProposalService(
        store=store,
        validator=default_guardrail_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_proposal_engine(flags),
    )


def guardrail_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98551.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98551.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_guardrail_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_guardrail_proposal_code(code: str) -> str:
    """Puts a guardrail proposal code in its canonical GP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GP-"):
        return clean
    return f"GP-{clean.replace(' ', '-')}"


def summarize_fallback_metric_reservations_for_proposal(items: list[FallbackMetricReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_guardrail_proposals_from_reservation(items: list[FallbackMetricReservation]) -> list[GuardrailProposal]:
    out: list[GuardrailProposal] = []
    for item in items:
        derived = new_guardrail_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_guardrail_proposal(item: GuardrailProposal) -> str:
    return metric_policy_bucket(item.net_exposure())
