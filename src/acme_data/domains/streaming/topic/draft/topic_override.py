"""Topic overrides: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicOverrideStatus(StrEnum):
    """Where a topic override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicOverride:
    """The record of a topic override and its current status."""

    code: str
    label: str
    row_count: int
    attempts: int
    contact_email: str
    score: float
    status: TopicOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicOverrideStatus) -> bool:
        match self.status:
            case TopicOverrideStatus.NEW:
                match next_:
                    case TopicOverrideStatus.RUNNING | TopicOverrideStatus.FAILED:
                        return True
                return False
            case TopicOverrideStatus.QUEUED:
                return next_ == TopicOverrideStatus.RUNNING
            case TopicOverrideStatus.RUNNING:
                return next_ == TopicOverrideStatus.DONE or next_ == TopicOverrideStatus.FAILED
            case TopicOverrideStatus.DONE:
                match next_:
                    case TopicOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.row_count) - self.score, 2)

    def copy(self) -> TopicOverride:
        return TopicOverride(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            attempts=self.attempts,
            contact_email=self.contact_email,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_override(code: str, label: str) -> TopicOverride:
    """Starts a topic override in status new."""
    return TopicOverride(
        code=code,
        label=label,
        row_count=0,
        attempts=0,
        contact_email="",
        score=0.0,
        status=TopicOverrideStatus.NEW,
    )


class TopicOverrideRule(Protocol):
    """A rule a topic override must pass. Check returns its problems, or none."""

    def check(self, item: TopicOverride) -> list[str]: ...


@dataclass
class TopicOverrideRequiredLabelRule:
    message: str

    def check(self, item: TopicOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TopicOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class TopicOverrideCodePrefixRule:
    prefix: str

    def check(self, item: TopicOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicOverrideValidator:
    """Runs every rule of a topic override."""

    rules: list[TopicOverrideRule]

    def validate(self, item: TopicOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_override_validator() -> TopicOverrideValidator:
    return TopicOverrideValidator(
        rules=[TopicOverrideRequiredLabelRule(message="topic override needs this field"), TopicOverrideAllowedCodeRule(allowed=["adaptive", "tiered"]), TopicOverrideCodePrefixRule(prefix="REF")],
    )


class TopicOverrideStore(Protocol):
    """Keeps topic overrides by code."""

    def find(self, code: str) -> TopicOverride | None: ...

    def save(self, item: TopicOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicOverride]: ...


@dataclass
class MemoryTopicOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicOverride]
    order: list[str]

    def find(self, code: str) -> TopicOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicOverride) -> None:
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

    def list(self) -> list[TopicOverride]:
        out: list[TopicOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_override_store() -> TopicOverrideStore:
    return MemoryTopicOverrideStore(items={}, order=[])


@dataclass
class CachedTopicOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicOverrideStore
    entries: dict[str, TopicOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicOverride]:
        return self.inner.list()


def new_cached_topic_override_store(inner: MemoryTopicOverrideStore, ttl: int, clock: Clock) -> TopicOverrideStore:
    return CachedTopicOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicOverrideQuery:
    """Selects topic overrides. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicOverride]) -> list[TopicOverride]:
        matched: list[TopicOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_overrides(store: TopicOverrideStore, query: TopicOverrideQuery) -> list[TopicOverride]:
    return query.apply(store.list())


class TopicOverrideStep(Protocol):
    """One step of the topic override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicOverride, value: float) -> float: ...


@dataclass
class LabelTopicOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TopicOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTopicOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTopicOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTopicOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTopicOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTopicOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicOverrideEngine:
    """Runs the topic override steps in order and keeps a trace of each."""

    steps: list[TopicOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicOverride) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[TopicOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_override_engine(flags: Registry) -> TopicOverrideEngine:
    return TopicOverrideEngine(
        steps=[LabelTopicOverrideAdjuster(factors={"south": 0.99}), FlaggedTopicOverrideAdjuster(flags=flags, flag="topic-override-global", percent=-7.9), PercentTopicOverrideAdjuster(percent=9.2), MinimumTopicOverrideAdjuster(minimum=3.1), CapTopicOverrideAdjuster(cap=3938.0), TieredTopicOverrideAdjuster(bounds=[3310.0, 6503.0], rates=[1.09, 1.19])],
        trace=[],
        floor=2.8,
        ceiling=1659.6,
    )


@dataclass
class TopicOverrideReport:
    """Totals of topic overrides by label."""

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


def build_topic_override_report(title: str, items: list[TopicOverride], clock: Clock) -> TopicOverrideReport:
    groups: dict[str, list[TopicOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return TopicOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_topic_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_topic_override(score: float) -> str:
    """Names the band a topic override score falls in."""
    if score < 19.7:
        return "ok"
    if score < 37.2:
        return "medium"
    if score < 70.1:
        return "high"
    if score < 83.6:
        return "watch"
    return "minimal"
