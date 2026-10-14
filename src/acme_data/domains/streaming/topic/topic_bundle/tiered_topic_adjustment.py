"""Tiered topic adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.ledger.dead_letter_notice import DeadLetterNotice
from acme_data.domains.streaming.dead_letter.ledger.pending_dead_letter_group import (
    pending_dead_letter_group_bucket,
)
from acme_data.domains.streaming.replay.replay_proposal.fallback_replay_policy import (
    classify_fallback_replay_policy,
)
from acme_data.domains.streaming.replay.replay_proposal.fallback_replay_proposal import FallbackReplayProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredTopicAdjustmentStatus(StrEnum):
    """Where a tiered topic adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredTopicAdjustment:
    """The record of a tiered topic adjustment and its current status."""

    code: str
    title: str
    owner_id: str
    score: float
    ends_at: int
    approved: bool
    job_id: str
    country: str
    segment: str
    status: TieredTopicAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTopicAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredTopicAdjustmentStatus) -> bool:
        match self.status:
            case TieredTopicAdjustmentStatus.IDLE:
                return next_ == TieredTopicAdjustmentStatus.WARMING
            case TieredTopicAdjustmentStatus.WARMING:
                return next_ == TieredTopicAdjustmentStatus.DRAINING
            case TieredTopicAdjustmentStatus.READY:
                return next_ == TieredTopicAdjustmentStatus.DRAINING or next_ == TieredTopicAdjustmentStatus.STOPPED
            case TieredTopicAdjustmentStatus.DRAINING:
                return next_ == TieredTopicAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: TieredTopicAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered topic adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered topic adjustment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.score - float(self.ends_at), 2)

    def copy(self) -> TieredTopicAdjustment:
        return TieredTopicAdjustment(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            score=self.score,
            ends_at=self.ends_at,
            approved=self.approved,
            job_id=self.job_id,
            country=self.country,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_topic_adjustment(code: str, title: str) -> TieredTopicAdjustment:
    """Starts a tiered topic adjustment in status idle."""
    return TieredTopicAdjustment(
        code=code,
        title=title,
        owner_id="",
        score=0.0,
        ends_at=0,
        approved=False,
        job_id="",
        country="",
        segment="",
        status=TieredTopicAdjustmentStatus.IDLE,
    )


class TieredTopicAdjustmentRule(Protocol):
    """A rule a tiered topic adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredTopicAdjustment) -> list[str]: ...


@dataclass
class TieredTopicAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: TieredTopicAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredTopicAdjustmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: TieredTopicAdjustment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredTopicAdjustmentRequiredOwnerIdRule:
    message: str

    def check(self, item: TieredTopicAdjustment) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTopicAdjustmentAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: TieredTopicAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is above maximum"]
        return []


@dataclass
class TieredTopicAdjustmentValidator:
    """Runs every rule of a tiered topic adjustment."""

    rules: list[TieredTopicAdjustmentRule]

    def validate(self, item: TieredTopicAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredTopicAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTopicAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_topic_adjustment_validator() -> TieredTopicAdjustmentValidator:
    return TieredTopicAdjustmentValidator(
        rules=[TieredTopicAdjustmentCodePrefixRule(prefix="REF"), TieredTopicAdjustmentScoreRangeRule(min=7.7, max=3216.0), TieredTopicAdjustmentRequiredOwnerIdRule(message="tiered topic adjustment needs this field"), TieredTopicAdjustmentAllowedOwnerIdRule(allowed=["strict", "adaptive"])],
    )


class TieredTopicAdjustmentStore(Protocol):
    """Keeps tiered topic adjustments by code."""

    def find(self, code: str) -> TieredTopicAdjustment | None: ...

    def save(self, item: TieredTopicAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTopicAdjustment]: ...


@dataclass
class MemoryTieredTopicAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTopicAdjustment]
    order: list[str]

    def find(self, code: str) -> TieredTopicAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTopicAdjustment) -> None:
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

    def list(self) -> list[TieredTopicAdjustment]:
        out: list[TieredTopicAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_topic_adjustment_store() -> TieredTopicAdjustmentStore:
    return MemoryTieredTopicAdjustmentStore(items={}, order=[])


@dataclass
class CachedTieredTopicAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTopicAdjustmentStore
    entries: dict[str, TieredTopicAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTopicAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTopicAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTopicAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTopicAdjustment]:
        return self.inner.list()


def new_cached_tiered_topic_adjustment_store(
    inner: MemoryTieredTopicAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TieredTopicAdjustmentStore:
    return CachedTieredTopicAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredTopicAdjustmentQuery:
    """Selects tiered topic adjustments. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTopicAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTopicAdjustment]) -> list[TieredTopicAdjustment]:
        matched: list[TieredTopicAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_topic_adjustments(
    store: TieredTopicAdjustmentStore,
    query: TieredTopicAdjustmentQuery,
) -> list[TieredTopicAdjustment]:
    return query.apply(store.list())


class TieredTopicAdjustmentModifier(Protocol):
    """One step of the tiered topic adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredTopicAdjustment, value: float) -> float: ...


@dataclass
class MinimumTieredTopicAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredTopicAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredTopicAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredTopicAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredTopicAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredTopicAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredTopicAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredTopicAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredTopicAdjustmentEngine:
    """Runs the tiered topic adjustment steps in order and keeps a trace of each."""

    steps: list[TieredTopicAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredTopicAdjustment) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredTopicAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_topic_adjustment_engine() -> TieredTopicAdjustmentEngine:
    return TieredTopicAdjustmentEngine(
        steps=[MinimumTieredTopicAdjustmentAdjuster(minimum=5.1), PercentTieredTopicAdjustmentAdjuster(percent=-4.6), CapTieredTopicAdjustmentAdjuster(cap=16381.0), TieredTieredTopicAdjustmentAdjuster(bounds=[997.0, 2684.0, 4303.0, 5347.0], rates=[0.84, 1.01, 1.06, 1.19])],
        trace=[],
        floor=2.0,
        ceiling=6328.3,
    )


@dataclass
class TieredTopicAdjustmentView:
    """How screens and exports show a tiered topic adjustment."""

    code: str
    title: str
    owner_id_text: str
    score_text: str
    ends_at: str
    approved_text: str
    job_id_text: str
    country_text: str
    segment_text: str
    status_label: str


def to_tiered_topic_adjustment_view(item: TieredTopicAdjustment) -> TieredTopicAdjustmentView:
    return TieredTopicAdjustmentView(
        code=item.code,
        title=item.title,
        owner_id_text=item.owner_id,
        score_text=format(item.score, ".2f"),
        ends_at=str(item.ends_at),
        approved_text=f"{item.approved}",
        job_id_text=item.job_id,
        country_text=item.country,
        segment_text=truncate(item.segment, 120),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_topic_adjustment_views(items: list[TieredTopicAdjustment]) -> list[TieredTopicAdjustmentView]:
    views: list[TieredTopicAdjustmentView] = []
    for item in items:
        views.append(to_tiered_topic_adjustment_view(item))
    return views


def sum_tiered_topic_adjustment_view(view: TieredTopicAdjustmentView) -> float:
    parsed_score = float(view.score_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_score + float(parsed_ends_at)


@dataclass
class TieredTopicAdjustmentReport:
    """Totals of tiered topic adjustments by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_topic_adjustment_report(
    title: str,
    items: list[TieredTopicAdjustment],
    clock: Clock,
) -> TieredTopicAdjustmentReport:
    groups: dict[str, list[TieredTopicAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredTopicAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return TieredTopicAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredTopicAdjustmentCoordinator:
    """Moves tiered topic adjustments through their life cycle and keeps a journal of what it did."""

    store: TieredTopicAdjustmentStore
    validator: TieredTopicAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: TieredTopicAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered topic adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredTopicAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered topic adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredTopicAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered topic adjustment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_tiered_topic_adjustment_coordinator(
    store: TieredTopicAdjustmentStore,
    clock: Clock,
) -> TieredTopicAdjustmentCoordinator:
    return TieredTopicAdjustmentCoordinator(
        store=store,
        validator=default_tiered_topic_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_topic_adjustment_engine(),
    )


def probe_tiered_topic_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-topic-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_topic_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30538.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30538.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_dead_letter_notices_for_adjustment(items: list[DeadLetterNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_tiered_topic_adjustments_from_notice(items: list[DeadLetterNotice]) -> list[TieredTopicAdjustment]:
    out: list[TieredTopicAdjustment] = []
    for item in items:
        derived = new_tiered_topic_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_tiered_topic_adjustment(item: TieredTopicAdjustment) -> str:
    return pending_dead_letter_group_bucket(item.adjusted_exposure())


def summarize_fallback_replay_proposals_for_adjustment(items: list[FallbackReplayProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_topic_adjustments_from_proposal(
    items: list[FallbackReplayProposal],
) -> list[TieredTopicAdjustment]:
    out: list[TieredTopicAdjustment] = []
    for item in items:
        derived = new_tiered_topic_adjustment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_tiered_topic_adjustment(item: TieredTopicAdjustment) -> str:
    return classify_fallback_replay_policy(item.adjusted_exposure())
