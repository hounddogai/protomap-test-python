"""Feature view exceptions: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.slot.shadow_agreement import ShadowAgreement
from acme_data.domains.mlops.shadow.slot.shadow_review import shadow_review_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FeatureViewExceptionStatus(StrEnum):
    """Where a feature view exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewException:
    """The record of a feature view exception and its current status."""

    code: str
    title: str
    maximum: float
    approved: bool
    channel: str
    window_days: int
    column: str
    pinned: bool
    status: FeatureViewExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewExceptionStatus) -> bool:
        match self.status:
            case FeatureViewExceptionStatus.PLANNED:
                match next_:
                    case FeatureViewExceptionStatus.IN_PROGRESS:
                        return True
                return False
            case FeatureViewExceptionStatus.SCHEDULED:
                match next_:
                    case FeatureViewExceptionStatus.CANCELLED:
                        return True
                return False
            case FeatureViewExceptionStatus.IN_PROGRESS:
                match next_:
                    case FeatureViewExceptionStatus.CANCELLED:
                        return True
                return False
            case FeatureViewExceptionStatus.COMPLETED:
                match next_:
                    case FeatureViewExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.maximum + float(self.window_days), 2)

    def copy(self) -> FeatureViewException:
        return FeatureViewException(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            approved=self.approved,
            channel=self.channel,
            window_days=self.window_days,
            column=self.column,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_feature_view_exception(code: str, title: str) -> FeatureViewException:
    """Starts a feature view exception in status planned."""
    return FeatureViewException(
        code=code,
        title=title,
        maximum=0.0,
        approved=False,
        channel="",
        window_days=0,
        column="",
        pinned=False,
        status=FeatureViewExceptionStatus.PLANNED,
    )


class FeatureViewExceptionRule(Protocol):
    """A rule a feature view exception must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewException) -> list[str]: ...


@dataclass
class FeatureViewExceptionRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewExceptionRequiredTitleRule:
    message: str

    def check(self, item: FeatureViewException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewExceptionMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewException) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewExceptionRequiredChannelRule:
    message: str

    def check(self, item: FeatureViewException) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewExceptionRequiredColumnRule:
    message: str

    def check(self, item: FeatureViewException) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewExceptionValidator:
    """Runs every rule of a feature view exception."""

    rules: list[FeatureViewExceptionRule]

    def validate(self, item: FeatureViewException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_exception_validator() -> FeatureViewExceptionValidator:
    return FeatureViewExceptionValidator(
        rules=[FeatureViewExceptionRequiredCodeRule(message="feature view exception needs an entry"), FeatureViewExceptionRequiredTitleRule(message="feature view exception needs an entry"), FeatureViewExceptionMaximumRangeRule(min=2.7, max=789.7), FeatureViewExceptionRequiredChannelRule(message="feature view exception needs a value"), FeatureViewExceptionRequiredColumnRule(message="feature view exception needs a value")],
    )


class FeatureViewExceptionStore(Protocol):
    """Keeps feature view exceptions by code."""

    def find(self, code: str) -> FeatureViewException | None: ...

    def save(self, item: FeatureViewException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewException]: ...


@dataclass
class MemoryFeatureViewExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewException]
    order: list[str]

    def find(self, code: str) -> FeatureViewException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewException) -> None:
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

    def list(self) -> list[FeatureViewException]:
        out: list[FeatureViewException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_exception_store() -> FeatureViewExceptionStore:
    return MemoryFeatureViewExceptionStore(items={}, order=[])


@dataclass
class CachedFeatureViewExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewExceptionStore
    entries: dict[str, FeatureViewException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewException]:
        return self.inner.list()


def new_cached_feature_view_exception_store(
    inner: MemoryFeatureViewExceptionStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewExceptionStore:
    return CachedFeatureViewExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewExceptionQuery:
    """Selects feature view exceptions. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewException]) -> list[FeatureViewException]:
        matched: list[FeatureViewException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_exceptions(
    store: FeatureViewExceptionStore,
    query: FeatureViewExceptionQuery,
) -> list[FeatureViewException]:
    return query.apply(store.list())


class FeatureViewExceptionAdjuster(Protocol):
    """One step of the feature view exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewException, value: float) -> float: ...


@dataclass
class FeatureViewExceptionMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: FeatureViewException, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredFeatureViewExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFeatureViewExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFeatureViewExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFeatureViewExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFeatureViewExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FeatureViewExceptionEngine:
    """Runs the feature view exception steps in order and keeps a trace of each."""

    steps: list[FeatureViewExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FeatureViewException) -> float:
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

    def evaluate_all(self, items: list[FeatureViewException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_feature_view_exception_engine(flags: Registry) -> FeatureViewExceptionEngine:
    return FeatureViewExceptionEngine(
        steps=[FeatureViewExceptionMaximumOffsetAdjuster(weight=0.59), TieredFeatureViewExceptionAdjuster(bounds=[1720.0, 1931.0, 7880.0], rates=[1.03, 0.8, 0.93]), RoundingFeatureViewExceptionAdjuster(step=0.25), PercentFeatureViewExceptionAdjuster(percent=18.0), FlaggedFeatureViewExceptionAdjuster(flags=flags, flag="feature-view-exception-adaptive", percent=7.0), MinimumFeatureViewExceptionAdjuster(minimum=2.0)],
        trace=[],
        floor=2.1,
        ceiling=41794.9,
    )


@dataclass
class FeatureViewExceptionCoordinator:
    """Moves feature view exceptions through their life cycle and keeps a journal of what it did."""

    store: FeatureViewExceptionStore
    validator: FeatureViewExceptionValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view exception {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_feature_view_exception_coordinator(
    store: FeatureViewExceptionStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewExceptionCoordinator:
    return FeatureViewExceptionCoordinator(
        store=store,
        validator=default_feature_view_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_exception_engine(flags),
    )


def probe_feature_view_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_feature_view_exception_code(code: str) -> str:
    """Puts a feature view exception code in its canonical FVE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVE-"):
        return clean
    return f"FVE-{clean.replace(' ', '-')}"


def feature_view_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_feature_view_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_shadow_agreements_for_exception(items: list[ShadowAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_feature_view_exceptions_from_agreement(items: list[ShadowAgreement]) -> list[FeatureViewException]:
    out: list[FeatureViewException] = []
    for item in items:
        derived = new_feature_view_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_feature_view_exception(item: FeatureViewException) -> float:
    return shadow_review_weight(7, True)
