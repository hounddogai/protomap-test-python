"""Replay agreements: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ReplayAgreementStatus(StrEnum):
    """Where a replay agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayAgreement:
    """One replay agreement, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    description: str
    minimum: float
    channel: str
    limit: int
    sample_rate: float
    attributes: dict[str, str]
    batch_size: int
    status: ReplayAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayAgreementStatus) -> bool:
        match self.status:
            case ReplayAgreementStatus.NEW:
                return next_ == ReplayAgreementStatus.QUEUED
            case ReplayAgreementStatus.QUEUED:
                match next_:
                    case ReplayAgreementStatus.RUNNING:
                        return True
                return False
            case ReplayAgreementStatus.RUNNING:
                match next_:
                    case ReplayAgreementStatus.DONE | ReplayAgreementStatus.FAILED:
                        return True
                return False
            case ReplayAgreementStatus.DONE:
                match next_:
                    case ReplayAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.batch_size) * float(self.limit), 2)

    def copy(self) -> ReplayAgreement:
        return ReplayAgreement(
            code=self.code,
            name=self.name,
            country=self.country,
            description=self.description,
            minimum=self.minimum,
            channel=self.channel,
            limit=self.limit,
            sample_rate=self.sample_rate,
            attributes=self.attributes,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_replay_agreement(code: str, name: str) -> ReplayAgreement:
    """Starts a replay agreement in status new."""
    return ReplayAgreement(
        code=code,
        name=name,
        country="",
        description="",
        minimum=0.0,
        channel="",
        limit=0,
        sample_rate=0.0,
        attributes={},
        batch_size=0,
        status=ReplayAgreementStatus.NEW,
    )


class ReplayAgreementRule(Protocol):
    """A rule a replay agreement must pass. Check returns its problems, or none."""

    def check(self, item: ReplayAgreement) -> list[str]: ...


@dataclass
class ReplayAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ReplayAgreement) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayAgreementLimitRangeRule:
    min: int
    max: int

    def check(self, item: ReplayAgreement) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ReplayAgreementRequiredCountryRule:
    message: str

    def check(self, item: ReplayAgreement) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayAgreementNameLengthRule:
    max_length: int

    def check(self, item: ReplayAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAgreementValidator:
    """Runs every rule of a replay agreement."""

    rules: list[ReplayAgreementRule]

    def validate(self, item: ReplayAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_agreement_validator() -> ReplayAgreementValidator:
    return ReplayAgreementValidator(
        rules=[ReplayAgreementMinimumRangeRule(min=1.7, max=4543.5), ReplayAgreementLimitRangeRule(min=16, max=255), ReplayAgreementRequiredCountryRule(message="replay agreement needs a value"), ReplayAgreementNameLengthRule(max_length=1000)],
    )


class ReplayAgreementStore(Protocol):
    """Keeps replay agreements by code."""

    def find(self, code: str) -> ReplayAgreement | None: ...

    def save(self, item: ReplayAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayAgreement]: ...


@dataclass
class MemoryReplayAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayAgreement]
    order: list[str]

    def find(self, code: str) -> ReplayAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayAgreement) -> None:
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

    def list(self) -> list[ReplayAgreement]:
        out: list[ReplayAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_agreement_store() -> ReplayAgreementStore:
    return MemoryReplayAgreementStore(items={}, order=[])


@dataclass
class CachedReplayAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayAgreementStore
    entries: dict[str, ReplayAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayAgreement]:
        return self.inner.list()


def new_cached_replay_agreement_store(
    inner: MemoryReplayAgreementStore,
    ttl: int,
    clock: Clock,
) -> ReplayAgreementStore:
    return CachedReplayAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayAgreementQuery:
    """Selects replay agreements. Empty fields match all."""

    country: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayAgreement) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayAgreement]) -> list[ReplayAgreement]:
        matched: list[ReplayAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_agreements(store: ReplayAgreementStore, query: ReplayAgreementQuery) -> list[ReplayAgreement]:
    return query.apply(store.list())


class ReplayAgreementFactor(Protocol):
    """One step of the replay agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayAgreement, value: float) -> float: ...


@dataclass
class ReplayAgreementMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: ReplayAgreement, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentReplayAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredReplayAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedReplayAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumReplayAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ReplayAgreementEngine:
    """Runs the replay agreement steps in order and keeps a trace of each."""

    steps: list[ReplayAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayAgreement) -> float:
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

    def evaluate_all(self, items: list[ReplayAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_agreement_engine(flags: Registry) -> ReplayAgreementEngine:
    return ReplayAgreementEngine(
        steps=[ReplayAgreementMinimumOffsetAdjuster(weight=1.84), PercentReplayAgreementAdjuster(percent=10.7), TieredReplayAgreementAdjuster(bounds=[305.0, 3231.0, 4659.0, 6131.0], rates=[0.97, 0.92, 1.06, 0.91]), FlaggedReplayAgreementAdjuster(flags=flags, flag="replay-agreement-lenient", percent=1.2), MinimumReplayAgreementAdjuster(minimum=41.0)],
        trace=[],
        floor=1.8,
        ceiling=15388.9,
    )


@dataclass
class ReplayAgreementView:
    """How screens and exports show a replay agreement."""

    code: str
    name_text: str
    country: str
    description_text: str
    minimum_text: str
    channel: str
    limit: str
    sample_rate: str
    batch_size: str
    status_label: str


def to_replay_agreement_view(item: ReplayAgreement) -> ReplayAgreementView:
    return ReplayAgreementView(
        code=item.code,
        name_text=item.name,
        country=item.country,
        description_text=item.description,
        minimum_text=format(item.minimum, ".2f"),
        channel=item.channel,
        limit=str(item.limit),
        sample_rate=format(item.sample_rate, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_replay_agreement_views(items: list[ReplayAgreement]) -> list[ReplayAgreementView]:
    views: list[ReplayAgreementView] = []
    for item in items:
        views.append(to_replay_agreement_view(item))
    return views


def sum_replay_agreement_view(view: ReplayAgreementView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_limit = int(view.limit)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_minimum + float(parsed_limit) + parsed_sample_rate


def replay_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def replay_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44515.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44515.0:
            break
        spent += amount
        accepted += 1
    return accepted


def replay_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
