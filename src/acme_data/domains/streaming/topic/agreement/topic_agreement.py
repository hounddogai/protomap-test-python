"""Topic agreements: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.budget.schema_budget import classify_schema_budget
from acme_data.domains.streaming.schema.budget.schema_threshold import SchemaThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TopicAgreementStatus(StrEnum):
    """Where a topic agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicAgreement:
    """One topic agreement, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    threshold: float
    summary: str
    region: str
    status: TopicAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicAgreementStatus) -> bool:
        match self.status:
            case TopicAgreementStatus.NEW:
                return next_ == TopicAgreementStatus.FAILED
            case TopicAgreementStatus.QUEUED:
                match next_:
                    case TopicAgreementStatus.DONE:
                        return True
                return False
            case TopicAgreementStatus.RUNNING:
                match next_:
                    case TopicAgreementStatus.DONE | TopicAgreementStatus.FAILED:
                        return True
                return False
            case TopicAgreementStatus.DONE:
                return next_ == TopicAgreementStatus.FAILED
        return False

    def move_to(self, next_: TopicAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'topic agreement'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> TopicAgreement:
        return TopicAgreement(
            code=self.code,
            name=self.name,
            column=self.column,
            threshold=self.threshold,
            summary=self.summary,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_topic_agreement(code: str, name: str) -> TopicAgreement:
    """Starts a topic agreement in status new."""
    return TopicAgreement(
        code=code,
        name=name,
        column="",
        threshold=0.0,
        summary="",
        region="",
        status=TopicAgreementStatus.NEW,
    )


class TopicAgreementRule(Protocol):
    """A rule a topic agreement must pass. Check returns its problems, or none."""

    def check(self, item: TopicAgreement) -> list[str]: ...


@dataclass
class TopicAgreementRequiredNameRule:
    message: str

    def check(self, item: TopicAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicAgreementThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TopicAgreement) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TopicAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TopicAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TopicAgreementCodePrefixRule:
    prefix: str

    def check(self, item: TopicAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicAgreementValidator:
    """Runs every rule of a topic agreement."""

    rules: list[TopicAgreementRule]

    def validate(self, item: TopicAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_agreement_validator() -> TopicAgreementValidator:
    return TopicAgreementValidator(
        rules=[TopicAgreementRequiredNameRule(message="topic agreement needs an entry"), TopicAgreementThresholdRangeRule(min=9.9, max=3853.5), TopicAgreementAllowedCodeRule(allowed=["tiered"]), TopicAgreementCodePrefixRule(prefix="OPS")],
    )


class TopicAgreementStore(Protocol):
    """Keeps topic agreements by code."""

    def find(self, code: str) -> TopicAgreement | None: ...

    def save(self, item: TopicAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicAgreement]: ...


@dataclass
class MemoryTopicAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicAgreement]
    order: list[str]

    def find(self, code: str) -> TopicAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicAgreement) -> None:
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

    def list(self) -> list[TopicAgreement]:
        out: list[TopicAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_agreement_store() -> TopicAgreementStore:
    return MemoryTopicAgreementStore(items={}, order=[])


@dataclass
class CachedTopicAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicAgreementStore
    entries: dict[str, TopicAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicAgreement]:
        return self.inner.list()


def new_cached_topic_agreement_store(
    inner: MemoryTopicAgreementStore,
    ttl: int,
    clock: Clock,
) -> TopicAgreementStore:
    return CachedTopicAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicAgreementQuery:
    """Selects topic agreements. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicAgreement) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicAgreement]) -> list[TopicAgreement]:
        matched: list[TopicAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_agreements(store: TopicAgreementStore, query: TopicAgreementQuery) -> list[TopicAgreement]:
    return query.apply(store.list())


class TopicAgreementStep(Protocol):
    """One step of the topic agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicAgreement, value: float) -> float: ...


@dataclass
class CapTopicAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTopicAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicAgreementThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: TopicAgreement, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RegionTopicAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: TopicAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicAgreementEngine:
    """Runs the topic agreement steps in order and keeps a trace of each."""

    steps: list[TopicAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_agreement_engine() -> TopicAgreementEngine:
    return TopicAgreementEngine(
        steps=[CapTopicAgreementAdjuster(cap=6803.0), TieredTopicAgreementAdjuster(bounds=[5157.0, 6055.0, 6416.0], rates=[1.15, 1.04, 1.11]), TopicAgreementThresholdOffsetAdjuster(weight=0.16), RegionTopicAgreementAdjuster(factors={"north": 1.19})],
        trace=[],
        floor=0.6,
        ceiling=7545.5,
    )


@dataclass
class TopicAgreementView:
    """How screens and exports show a topic agreement."""

    code: str
    name: str
    column: str
    threshold: str
    summary: str
    region_text: str
    status_label: str


def to_topic_agreement_view(item: TopicAgreement) -> TopicAgreementView:
    return TopicAgreementView(
        code=item.code,
        name=item.name,
        column=item.column,
        threshold=format(item.threshold, ".2f"),
        summary=item.summary,
        region_text=truncate(item.region, 40),
        status_label=f"{item.status}".upper(),
    )


def to_topic_agreement_views(items: list[TopicAgreement]) -> list[TopicAgreementView]:
    views: list[TopicAgreementView] = []
    for item in items:
        views.append(to_topic_agreement_view(item))
    return views


def sum_topic_agreement_view(view: TopicAgreementView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


def topic_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_topic_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_schema_thresholds_for_agreement(items: list[SchemaThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_topic_agreements_from_threshold(items: list[SchemaThreshold]) -> list[TopicAgreement]:
    out: list[TopicAgreement] = []
    for item in items:
        derived = new_topic_agreement(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_topic_agreement(item: TopicAgreement) -> str:
    return classify_schema_budget(item.measured_value())
