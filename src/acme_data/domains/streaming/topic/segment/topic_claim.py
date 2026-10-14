"""Topic claims: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TopicClaimStatus(StrEnum):
    """Where a topic claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TopicClaim:
    """One topic claim, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    feature_name: str
    discount: float
    region: str
    score: float
    approved: bool
    cost: float
    status: TopicClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TopicClaimStatus) -> bool:
        match self.status:
            case TopicClaimStatus.IDLE:
                return next_ == TopicClaimStatus.READY
            case TopicClaimStatus.WARMING:
                return next_ == TopicClaimStatus.DRAINING
            case TopicClaimStatus.READY:
                match next_:
                    case TopicClaimStatus.STOPPED:
                        return True
                return False
            case TopicClaimStatus.DRAINING:
                return next_ == TopicClaimStatus.STOPPED
        return False

    def move_to(self, next_: TopicClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.score - self.cost, 2)

    def copy(self) -> TopicClaim:
        return TopicClaim(
            code=self.code,
            name=self.name,
            weight=self.weight,
            feature_name=self.feature_name,
            discount=self.discount,
            region=self.region,
            score=self.score,
            approved=self.approved,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_topic_claim(code: str, name: str) -> TopicClaim:
    """Starts a topic claim in status idle."""
    return TopicClaim(
        code=code,
        name=name,
        weight=0.0,
        feature_name="",
        discount=0.0,
        region="",
        score=0.0,
        approved=False,
        cost=0.0,
        status=TopicClaimStatus.IDLE,
    )


class TopicClaimRule(Protocol):
    """A rule a topic claim must pass. Check returns its problems, or none."""

    def check(self, item: TopicClaim) -> list[str]: ...


@dataclass
class TopicClaimRequiredRegionRule:
    message: str

    def check(self, item: TopicClaim) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicClaimAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: TopicClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is blocked"]
        return []


@dataclass
class TopicClaimCodeLengthRule:
    max_length: int

    def check(self, item: TopicClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicClaimRequiredCodeRule:
    message: str

    def check(self, item: TopicClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicClaimValidator:
    """Runs every rule of a topic claim."""

    rules: list[TopicClaimRule]

    def validate(self, item: TopicClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_claim_validator() -> TopicClaimValidator:
    return TopicClaimValidator(
        rules=[TopicClaimRequiredRegionRule(message="topic claim needs a value"), TopicClaimAllowedFeatureNameRule(allowed=["primary"]), TopicClaimCodeLengthRule(max_length=120), TopicClaimRequiredCodeRule(message="topic claim needs an entry")],
    )


class TopicClaimStore(Protocol):
    """Keeps topic claims by code."""

    def find(self, code: str) -> TopicClaim | None: ...

    def save(self, item: TopicClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicClaim]: ...


@dataclass
class MemoryTopicClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicClaim]
    order: list[str]

    def find(self, code: str) -> TopicClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicClaim) -> None:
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

    def list(self) -> list[TopicClaim]:
        out: list[TopicClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_claim_store() -> TopicClaimStore:
    return MemoryTopicClaimStore(items={}, order=[])


@dataclass
class CachedTopicClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicClaimStore
    entries: dict[str, TopicClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicClaim]:
        return self.inner.list()


def new_cached_topic_claim_store(inner: MemoryTopicClaimStore, ttl: int, clock: Clock) -> TopicClaimStore:
    return CachedTopicClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicClaimQuery:
    """Selects topic claims. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicClaim]) -> list[TopicClaim]:
        matched: list[TopicClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_claims(store: TopicClaimStore, query: TopicClaimQuery) -> list[TopicClaim]:
    return query.apply(store.list())


class TopicClaimModifier(Protocol):
    """One step of the topic claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicClaim, value: float) -> float: ...


@dataclass
class MinimumTopicClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTopicClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTopicClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTopicClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTopicClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicClaimEngine:
    """Runs the topic claim steps in order and keeps a trace of each."""

    steps: list[TopicClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicClaim) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[TopicClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_claim_engine(flags: Registry) -> TopicClaimEngine:
    return TopicClaimEngine(
        steps=[MinimumTopicClaimAdjuster(minimum=0.8), RoundingTopicClaimAdjuster(step=0.1), TieredTopicClaimAdjuster(bounds=[2122.0, 5559.0], rates=[0.94, 0.83]), FlaggedTopicClaimAdjuster(flags=flags, flag="topic-claim-scheduled", percent=0.3), PercentTopicClaimAdjuster(percent=24.5)],
        trace=[],
        floor=0.0,
        ceiling=40699.2,
    )


@dataclass
class TopicClaimView:
    """How screens and exports show a topic claim."""

    code: str
    name: str
    weight: str
    feature_name: str
    discount: str
    region: str
    score: str
    approved_text: str
    cost: str
    status_label: str


def to_topic_claim_view(item: TopicClaim) -> TopicClaimView:
    return TopicClaimView(
        code=item.code,
        name=truncate(item.name, 80),
        weight=format(item.weight, ".2f"),
        feature_name=truncate(item.feature_name, 120),
        discount=format(item.discount, ".2f"),
        region=item.region,
        score=format(item.score, ".2f"),
        approved_text=f"{item.approved}",
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_claim_views(items: list[TopicClaim]) -> list[TopicClaimView]:
    views: list[TopicClaimView] = []
    for item in items:
        views.append(to_topic_claim_view(item))
    return views


def sum_topic_claim_view(view: TopicClaimView) -> float:
    parsed_weight = float(view.weight)
    parsed_discount = float(view.discount)
    parsed_score = float(view.score)
    return parsed_weight + parsed_discount + parsed_score


@dataclass
class TopicClaimDesk:
    """Moves topic claims through their life cycle and keeps a journal of what it did."""

    store: TopicClaimStore
    validator: TopicClaimValidator
    clock: Clock
    journal: list[str]
    engine: TopicClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicClaimStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicClaimStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic claim {code} not found")
        result = self.engine.compute(item)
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


def new_topic_claim_desk(store: TopicClaimStore, clock: Clock, flags: Registry) -> TopicClaimDesk:
    return TopicClaimDesk(
        store=store,
        validator=default_topic_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_claim_engine(flags),
    )


def normalize_topic_claim_code(code: str) -> str:
    """Puts a topic claim code in its canonical TC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TC-"):
        return clean
    return f"TC-{clean.replace(' ', '-')}"


def topic_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def topic_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_topic_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
