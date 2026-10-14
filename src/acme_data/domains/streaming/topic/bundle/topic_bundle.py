"""Topic bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.metric.topic_metric import classify_topic_metric
from acme_data.domains.streaming.topic.metric.topic_variance import TopicVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class TopicBundleStatus(StrEnum):
    """Where a topic bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicBundle:
    """One topic bundle, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    feature_name: str
    attempts: int
    budget: float
    pinned: bool
    status: TopicBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicBundleStatus) -> bool:
        match self.status:
            case TopicBundleStatus.PROPOSED:
                return next_ == TopicBundleStatus.REJECTED
            case TopicBundleStatus.APPROVED:
                return next_ == TopicBundleStatus.WITHDRAWN
            case TopicBundleStatus.REJECTED:
                return next_ == TopicBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: TopicBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.attempts) + float(self.row_count), 2)

    def copy(self) -> TopicBundle:
        return TopicBundle(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            feature_name=self.feature_name,
            attempts=self.attempts,
            budget=self.budget,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_bundle(code: str, title: str) -> TopicBundle:
    """Starts a topic bundle in status proposed."""
    return TopicBundle(
        code=code,
        title=title,
        row_count=0,
        feature_name="",
        attempts=0,
        budget=0.0,
        pinned=False,
        status=TopicBundleStatus.PROPOSED,
    )


class TopicBundleRule(Protocol):
    """A rule a topic bundle must pass. Check returns its problems, or none."""

    def check(self, item: TopicBundle) -> list[str]: ...


@dataclass
class TopicBundleFeatureNameLengthRule:
    max_length: int

    def check(self, item: TopicBundle) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBundleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TopicBundle) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicBundlePinnedGuardRule:
    limit: int

    def check(self, item: TopicBundle) -> list[str]:
        if item.pinned and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TopicBundleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TopicBundle) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class TopicBundleAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: TopicBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is too long"]
        return []


@dataclass
class TopicBundleTitleLengthRule:
    max_length: int

    def check(self, item: TopicBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBundleValidator:
    """Runs every rule of a topic bundle."""

    rules: list[TopicBundleRule]

    def validate(self, item: TopicBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_bundle_validator() -> TopicBundleValidator:
    return TopicBundleValidator(
        rules=[TopicBundleFeatureNameLengthRule(max_length=16), TopicBundleAttemptsRangeRule(min=16, max=3600), TopicBundlePinnedGuardRule(limit=32), TopicBundleBudgetRangeRule(min=6.6, max=3513.7), TopicBundleAllowedFeatureNameRule(allowed=[]), TopicBundleTitleLengthRule(max_length=255)],
    )


class TopicBundleStore(Protocol):
    """Keeps topic bundles by code."""

    def find(self, code: str) -> TopicBundle | None: ...

    def save(self, item: TopicBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicBundle]: ...


@dataclass
class MemoryTopicBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicBundle]
    order: list[str]

    def find(self, code: str) -> TopicBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicBundle) -> None:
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

    def list(self) -> list[TopicBundle]:
        out: list[TopicBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_bundle_store() -> TopicBundleStore:
    return MemoryTopicBundleStore(items={}, order=[])


@dataclass
class CachedTopicBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicBundleStore
    entries: dict[str, TopicBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicBundle]:
        return self.inner.list()


def new_cached_topic_bundle_store(inner: MemoryTopicBundleStore, ttl: int, clock: Clock) -> TopicBundleStore:
    return CachedTopicBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicBundleQuery:
    """Selects topic bundles. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicBundle]) -> list[TopicBundle]:
        matched: list[TopicBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_bundles(store: TopicBundleStore, query: TopicBundleQuery) -> list[TopicBundle]:
    return query.apply(store.list())


class TopicBundleModifier(Protocol):
    """One step of the topic bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicBundle, value: float) -> float: ...


@dataclass
class FlaggedTopicBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTopicBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTopicBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicBundleAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: TopicBundle, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumTopicBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTopicBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicBundleEngine:
    """Runs the topic bundle steps in order and keeps a trace of each."""

    steps: list[TopicBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TopicBundle) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[TopicBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_topic_bundle_engine(flags: Registry) -> TopicBundleEngine:
    return TopicBundleEngine(
        steps=[FlaggedTopicBundleAdjuster(flags=flags, flag="topic-bundle-adaptive", percent=6.5), TieredTopicBundleAdjuster(bounds=[5572.0, 8162.0], rates=[0.92, 0.88]), PercentTopicBundleAdjuster(percent=11.2), TopicBundleAttemptsOffsetAdjuster(weight=1.41), MinimumTopicBundleAdjuster(minimum=42.0), CapTopicBundleAdjuster(cap=38636.0)],
        trace=[],
        floor=1.5,
        ceiling=85477.2,
    )


@dataclass
class TopicBundleView:
    """How screens and exports show a topic bundle."""

    code_text: str
    title: str
    row_count: str
    feature_name: str
    attempts: str
    budget: str
    pinned_text: str
    status_label: str


def to_topic_bundle_view(item: TopicBundle) -> TopicBundleView:
    return TopicBundleView(
        code_text=item.code,
        title=item.title,
        row_count=str(item.row_count),
        feature_name=truncate(item.feature_name, 40),
        attempts=str(item.attempts),
        budget=format(item.budget, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_topic_bundle_views(items: list[TopicBundle]) -> list[TopicBundleView]:
    views: list[TopicBundleView] = []
    for item in items:
        views.append(to_topic_bundle_view(item))
    return views


def sum_topic_bundle_view(view: TopicBundleView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_attempts = int(view.attempts)
    parsed_budget = float(view.budget)
    return float(parsed_row_count) + float(parsed_attempts) + parsed_budget


@dataclass
class TopicBundleCoordinator:
    """Moves topic bundles through their life cycle and keeps a journal of what it did."""

    store: TopicBundleStore
    validator: TopicBundleValidator
    clock: Clock
    journal: list[str]
    engine: TopicBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_topic_bundle_coordinator(store: TopicBundleStore, clock: Clock, flags: Registry) -> TopicBundleCoordinator:
    return TopicBundleCoordinator(
        store=store,
        validator=default_topic_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_bundle_engine(flags),
    )


def topic_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_topic_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_topic_bundle(score: float) -> str:
    """Names the band a topic bundle score falls in."""
    if score < 5.1:
        return "minimal"
    if score < 89.3:
        return "watch"
    return "critical"


def summarize_topic_variances_for_bundle(items: list[TopicVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_topic_bundles_from_variance(items: list[TopicVariance]) -> list[TopicBundle]:
    out: list[TopicBundle] = []
    for item in items:
        derived = new_topic_bundle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_topic_bundle(item: TopicBundle) -> str:
    return classify_topic_metric(item.effective_total())
