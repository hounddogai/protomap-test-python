"""Topic digests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicDigestStatus(StrEnum):
    """Where a topic digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicDigest:
    """The record of a topic digest and its current status."""

    code: str
    name: str
    ceiling: float
    weight: float
    version: int
    country: str
    watermark: int
    timezone: str
    status: TopicDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicDigestStatus) -> bool:
        match self.status:
            case TopicDigestStatus.NEW:
                match next_:
                    case TopicDigestStatus.RUNNING | TopicDigestStatus.FAILED:
                        return True
                return False
            case TopicDigestStatus.QUEUED:
                match next_:
                    case TopicDigestStatus.DONE:
                        return True
                return False
            case TopicDigestStatus.RUNNING:
                match next_:
                    case TopicDigestStatus.DONE | TopicDigestStatus.FAILED:
                        return True
                return False
            case TopicDigestStatus.DONE:
                match next_:
                    case TopicDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'topic digest'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.watermark) * float(self.version), 2)

    def copy(self) -> TopicDigest:
        return TopicDigest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            weight=self.weight,
            version=self.version,
            country=self.country,
            watermark=self.watermark,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_topic_digest(code: str, name: str) -> TopicDigest:
    """Starts a topic digest in status new."""
    return TopicDigest(
        code=code,
        name=name,
        ceiling=0.0,
        weight=0.0,
        version=0,
        country="",
        watermark=0,
        timezone="",
        status=TopicDigestStatus.NEW,
    )


class TopicDigestRule(Protocol):
    """A rule a topic digest must pass. Check returns its problems, or none."""

    def check(self, item: TopicDigest) -> list[str]: ...


@dataclass
class TopicDigestCodeLengthRule:
    max_length: int

    def check(self, item: TopicDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicDigestAllowedNameRule:
    allowed: list[str]

    def check(self, item: TopicDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class TopicDigestRequiredNameRule:
    message: str

    def check(self, item: TopicDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicDigestValidator:
    """Runs every rule of a topic digest."""

    rules: list[TopicDigestRule]

    def validate(self, item: TopicDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_digest_validator() -> TopicDigestValidator:
    return TopicDigestValidator(
        rules=[TopicDigestCodeLengthRule(max_length=64), TopicDigestAllowedNameRule(allowed=["global", "pending", "lenient"]), TopicDigestRequiredNameRule(message="topic digest needs a value")],
    )


class TopicDigestStore(Protocol):
    """Keeps topic digests by code."""

    def find(self, code: str) -> TopicDigest | None: ...

    def save(self, item: TopicDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicDigest]: ...


@dataclass
class MemoryTopicDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicDigest]
    order: list[str]

    def find(self, code: str) -> TopicDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicDigest) -> None:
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

    def list(self) -> list[TopicDigest]:
        out: list[TopicDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_digest_store() -> TopicDigestStore:
    return MemoryTopicDigestStore(items={}, order=[])


@dataclass
class CachedTopicDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicDigestStore
    entries: dict[str, TopicDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicDigest]:
        return self.inner.list()


def new_cached_topic_digest_store(inner: MemoryTopicDigestStore, ttl: int, clock: Clock) -> TopicDigestStore:
    return CachedTopicDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicDigestQuery:
    """Selects topic digests. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicDigest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicDigest]) -> list[TopicDigest]:
        matched: list[TopicDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_digests(store: TopicDigestStore, query: TopicDigestQuery) -> list[TopicDigest]:
    return query.apply(store.list())


class TopicDigestModifier(Protocol):
    """One step of the topic digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicDigest, value: float) -> float: ...


@dataclass
class CountryTopicDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TopicDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTopicDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTopicDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicDigestEngine:
    """Runs the topic digest steps in order and keeps a trace of each."""

    steps: list[TopicDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicDigest) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_digest_engine(flags: Registry) -> TopicDigestEngine:
    return TopicDigestEngine(
        steps=[CountryTopicDigestAdjuster(factors={"south": 1.22, "online": 1.35, "west": 1.26}), MinimumTopicDigestAdjuster(minimum=15.2), FlaggedTopicDigestAdjuster(flags=flags, flag="topic-digest-fallback", percent=4.2)],
        trace=[],
        floor=0.4,
        ceiling=51246.3,
    )


@dataclass
class TopicDigestReport:
    """Totals of topic digests by country."""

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


def build_topic_digest_report(title: str, items: list[TopicDigest], clock: Clock) -> TopicDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return TopicDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_topic_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
