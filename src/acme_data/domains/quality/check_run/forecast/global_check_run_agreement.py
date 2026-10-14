"""Global check run agreements: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_score.capped_rule_set_score import CappedRuleSetScore
from acme_data.domains.quality.rule_set.set_score.regional_rule_set_score import classify_regional_rule_set_score
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalCheckRunAgreementStatus(StrEnum):
    """Where a global check run agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalCheckRunAgreement:
    """The record of a global check run agreement and its current status."""

    code: str
    title: str
    pinned: bool
    feature_name: str
    channel: str
    grace_days: int
    status: GlobalCheckRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCheckRunAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalCheckRunAgreementStatus) -> bool:
        match self.status:
            case GlobalCheckRunAgreementStatus.REQUESTED:
                return next_ == GlobalCheckRunAgreementStatus.GRANTED or next_ == GlobalCheckRunAgreementStatus.EXPIRED
            case GlobalCheckRunAgreementStatus.GRANTED:
                match next_:
                    case GlobalCheckRunAgreementStatus.EXPIRED:
                        return True
                return False
            case GlobalCheckRunAgreementStatus.REVOKED:
                return next_ == GlobalCheckRunAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalCheckRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global check run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global check run agreement'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> GlobalCheckRunAgreement:
        return GlobalCheckRunAgreement(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            feature_name=self.feature_name,
            channel=self.channel,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_check_run_agreement(code: str, title: str) -> GlobalCheckRunAgreement:
    """Starts a global check run agreement in status requested."""
    return GlobalCheckRunAgreement(
        code=code,
        title=title,
        pinned=False,
        feature_name="",
        channel="",
        grace_days=0,
        status=GlobalCheckRunAgreementStatus.REQUESTED,
    )


class GlobalCheckRunAgreementStore(Protocol):
    """Keeps global check run agreements by code."""

    def find(self, code: str) -> GlobalCheckRunAgreement | None: ...

    def save(self, item: GlobalCheckRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCheckRunAgreement]: ...


@dataclass
class MemoryGlobalCheckRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCheckRunAgreement]
    order: list[str]

    def find(self, code: str) -> GlobalCheckRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCheckRunAgreement) -> None:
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

    def list(self) -> list[GlobalCheckRunAgreement]:
        out: list[GlobalCheckRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_check_run_agreement_store() -> GlobalCheckRunAgreementStore:
    return MemoryGlobalCheckRunAgreementStore(items={}, order=[])


@dataclass
class CachedGlobalCheckRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCheckRunAgreementStore
    entries: dict[str, GlobalCheckRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCheckRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCheckRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCheckRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCheckRunAgreement]:
        return self.inner.list()


def new_cached_global_check_run_agreement_store(
    inner: MemoryGlobalCheckRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> GlobalCheckRunAgreementStore:
    return CachedGlobalCheckRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCheckRunAgreementQuery:
    """Selects global check run agreements. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCheckRunAgreement) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCheckRunAgreement]) -> list[GlobalCheckRunAgreement]:
        matched: list[GlobalCheckRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_check_run_agreements(
    store: GlobalCheckRunAgreementStore,
    query: GlobalCheckRunAgreementQuery,
) -> list[GlobalCheckRunAgreement]:
    return query.apply(store.list())


class GlobalCheckRunAgreementAdjuster(Protocol):
    """One step of the global check run agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float: ...


@dataclass
class RoundingGlobalCheckRunAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalCheckRunAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelGlobalCheckRunAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalCheckRunAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalCheckRunAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalCheckRunAgreementGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: GlobalCheckRunAgreement, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class GlobalCheckRunAgreementEngine:
    """Runs the global check run agreement steps in order and keeps a trace of each."""

    steps: list[GlobalCheckRunAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalCheckRunAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCheckRunAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_check_run_agreement_engine(flags: Registry) -> GlobalCheckRunAgreementEngine:
    return GlobalCheckRunAgreementEngine(
        steps=[RoundingGlobalCheckRunAgreementAdjuster(step=1.0), PercentGlobalCheckRunAgreementAdjuster(percent=-22.1), ChannelGlobalCheckRunAgreementAdjuster(factors={"north": 1.07}), FlaggedGlobalCheckRunAgreementAdjuster(flags=flags, flag="global-check-run-agreement-primary", percent=0.0), TieredGlobalCheckRunAgreementAdjuster(bounds=[934.0, 3060.0, 6358.0, 8294.0], rates=[1.04, 0.93, 1.14, 1.14]), GlobalCheckRunAgreementGraceDaysOffsetAdjuster(weight=0.5)],
        trace=[],
        floor=0.7,
        ceiling=92119.9,
    )


@dataclass
class GlobalCheckRunAgreementView:
    """How screens and exports show a global check run agreement."""

    code: str
    title_text: str
    pinned_text: str
    feature_name: str
    channel: str
    grace_days: str
    status_label: str


def to_global_check_run_agreement_view(item: GlobalCheckRunAgreement) -> GlobalCheckRunAgreementView:
    return GlobalCheckRunAgreementView(
        code=item.code,
        title_text=item.title,
        pinned_text=f"{item.pinned}",
        feature_name=truncate(item.feature_name, 80),
        channel=item.channel,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_global_check_run_agreement_views(items: list[GlobalCheckRunAgreement]) -> list[GlobalCheckRunAgreementView]:
    views: list[GlobalCheckRunAgreementView] = []
    for item in items:
        views.append(to_global_check_run_agreement_view(item))
    return views


def sum_global_check_run_agreement_view(view: GlobalCheckRunAgreementView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


def normalize_global_check_run_agreement_code(code: str) -> str:
    """Puts a global check run agreement code in its canonical GCRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCRA-"):
        return clean
    return f"GCRA-{clean.replace(' ', '-')}"


def global_check_run_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48144.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48144.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_check_run_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-check-run-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_rule_set_scores_for_agreement(items: list[CappedRuleSetScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_global_check_run_agreements_from_score(items: list[CappedRuleSetScore]) -> list[GlobalCheckRunAgreement]:
    out: list[GlobalCheckRunAgreement] = []
    for item in items:
        derived = new_global_check_run_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_global_check_run_agreement(item: GlobalCheckRunAgreement) -> str:
    return classify_regional_rule_set_score(item.measured_value())
