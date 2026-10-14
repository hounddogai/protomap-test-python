"""Default training run preferences: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultTrainingRunPreferenceStatus(StrEnum):
    """Where a default training run preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultTrainingRunPreference:
    """The record of a default training run preference and its current status."""

    code: str
    title: str
    threshold: float
    bytes_scanned: int
    reviewer: str
    status: DefaultTrainingRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunPreferenceStatus) -> bool:
        match self.status:
            case DefaultTrainingRunPreferenceStatus.DRAFT:
                return next_ == DefaultTrainingRunPreferenceStatus.ACTIVE or next_ == DefaultTrainingRunPreferenceStatus.CLOSED
            case DefaultTrainingRunPreferenceStatus.PENDING:
                return next_ == DefaultTrainingRunPreferenceStatus.ACTIVE
            case DefaultTrainingRunPreferenceStatus.ACTIVE:
                match next_:
                    case DefaultTrainingRunPreferenceStatus.SUSPENDED | DefaultTrainingRunPreferenceStatus.CLOSED:
                        return True
                return False
            case DefaultTrainingRunPreferenceStatus.SUSPENDED:
                return next_ == DefaultTrainingRunPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: DefaultTrainingRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default training run preference'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.threshold, 2)

    def copy(self) -> DefaultTrainingRunPreference:
        return DefaultTrainingRunPreference(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_training_run_preference(code: str, title: str) -> DefaultTrainingRunPreference:
    """Starts a default training run preference in status draft."""
    return DefaultTrainingRunPreference(
        code=code,
        title=title,
        threshold=0.0,
        bytes_scanned=0,
        reviewer="",
        status=DefaultTrainingRunPreferenceStatus.DRAFT,
    )


class DefaultTrainingRunPreferenceRule(Protocol):
    """A rule a default training run preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunPreference) -> list[str]: ...


@dataclass
class DefaultTrainingRunPreferenceRequiredReviewerRule:
    message: str

    def check(self, item: DefaultTrainingRunPreference) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunPreferenceReviewerLengthRule:
    max_length: int

    def check(self, item: DefaultTrainingRunPreference) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTrainingRunPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTrainingRunPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTrainingRunPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: DefaultTrainingRunPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTrainingRunPreferenceValidator:
    """Runs every rule of a default training run preference."""

    rules: list[DefaultTrainingRunPreferenceRule]

    def validate(self, item: DefaultTrainingRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTrainingRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_preference_validator() -> DefaultTrainingRunPreferenceValidator:
    return DefaultTrainingRunPreferenceValidator(
        rules=[DefaultTrainingRunPreferenceRequiredReviewerRule(message="default training run preference needs a value"), DefaultTrainingRunPreferenceReviewerLengthRule(max_length=64), DefaultTrainingRunPreferenceCodePrefixRule(prefix="ACM"), DefaultTrainingRunPreferenceTitleLengthRule(max_length=120)],
    )


class DefaultTrainingRunPreferenceStore(Protocol):
    """Keeps default training run preferences by code."""

    def find(self, code: str) -> DefaultTrainingRunPreference | None: ...

    def save(self, item: DefaultTrainingRunPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunPreference]: ...


@dataclass
class MemoryDefaultTrainingRunPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunPreference]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunPreference) -> None:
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

    def list(self) -> list[DefaultTrainingRunPreference]:
        out: list[DefaultTrainingRunPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_preference_store() -> DefaultTrainingRunPreferenceStore:
    return MemoryDefaultTrainingRunPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunPreferenceStore
    entries: dict[str, DefaultTrainingRunPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunPreference]:
        return self.inner.list()


def new_cached_default_training_run_preference_store(
    inner: MemoryDefaultTrainingRunPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunPreferenceStore:
    return CachedDefaultTrainingRunPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunPreferenceQuery:
    """Selects default training run preferences. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunPreference]) -> list[DefaultTrainingRunPreference]:
        matched: list[DefaultTrainingRunPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_preferences(
    store: DefaultTrainingRunPreferenceStore,
    query: DefaultTrainingRunPreferenceQuery,
) -> list[DefaultTrainingRunPreference]:
    return query.apply(store.list())


class DefaultTrainingRunPreferenceAdjuster(Protocol):
    """One step of the default training run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float: ...


@dataclass
class TitleDefaultTrainingRunPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultTrainingRunPreferenceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class RoundingDefaultTrainingRunPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultTrainingRunPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultTrainingRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultTrainingRunPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultTrainingRunPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultTrainingRunPreferenceEngine:
    """Runs the default training run preference steps in order and keeps a trace of each."""

    steps: list[DefaultTrainingRunPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultTrainingRunPreference) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultTrainingRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_training_run_preference_engine(flags: Registry) -> DefaultTrainingRunPreferenceEngine:
    return DefaultTrainingRunPreferenceEngine(
        steps=[TitleDefaultTrainingRunPreferenceAdjuster(factors={"east": 1.31, "south": 0.91}), DefaultTrainingRunPreferenceBytesScannedOffsetAdjuster(weight=1.35), RoundingDefaultTrainingRunPreferenceAdjuster(step=5.0), FlaggedDefaultTrainingRunPreferenceAdjuster(flags=flags, flag="default-training-run-preference-seasonal", percent=7.1), PercentDefaultTrainingRunPreferenceAdjuster(percent=-1.7), TieredDefaultTrainingRunPreferenceAdjuster(bounds=[5939.0, 7491.0], rates=[0.95, 1.06])],
        trace=[],
        floor=0.8,
        ceiling=79754.3,
    )


@dataclass
class DefaultTrainingRunPreferenceView:
    """How screens and exports show a default training run preference."""

    code_text: str
    title_text: str
    threshold: str
    bytes_scanned_text: str
    reviewer: str
    status_label: str


def to_default_training_run_preference_view(item: DefaultTrainingRunPreference) -> DefaultTrainingRunPreferenceView:
    return DefaultTrainingRunPreferenceView(
        code_text=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_default_training_run_preference_views(
    items: list[DefaultTrainingRunPreference],
) -> list[DefaultTrainingRunPreferenceView]:
    views: list[DefaultTrainingRunPreferenceView] = []
    for item in items:
        views.append(to_default_training_run_preference_view(item))
    return views


def sum_default_training_run_preference_view(view: DefaultTrainingRunPreferenceView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_threshold + float(parsed_bytes_scanned)


def probe_default_training_run_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-training-run-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_training_run_preference(score: float) -> str:
    """Names the band a default training run preference score falls in."""
    if score < 4.9:
        return "low"
    if score < 62.7:
        return "medium"
    if score < 92.3:
        return "minimal"
    return "elevated"


def default_training_run_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52252.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52252.0:
            break
        spent += amount
        accepted += 1
    return accepted
