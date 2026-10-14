"""Expectation overrides: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationOverrideStatus(StrEnum):
    """Where a expectation override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationOverride:
    """One expectation override, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    owner_id: str
    feature_name: str
    duration_minutes: int
    checksum: str
    freshness_hours: int
    status: ExpectationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationOverrideStatus) -> bool:
        match self.status:
            case ExpectationOverrideStatus.PROPOSED:
                return next_ == ExpectationOverrideStatus.APPROVED or next_ == ExpectationOverrideStatus.WITHDRAWN
            case ExpectationOverrideStatus.APPROVED:
                return next_ == ExpectationOverrideStatus.REJECTED or next_ == ExpectationOverrideStatus.WITHDRAWN
            case ExpectationOverrideStatus.REJECTED:
                return next_ == ExpectationOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExpectationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) - float(self.duration_minutes), 2)

    def copy(self) -> ExpectationOverride:
        return ExpectationOverride(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            owner_id=self.owner_id,
            feature_name=self.feature_name,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_expectation_override(code: str, title: str) -> ExpectationOverride:
    """Starts a expectation override in status proposed."""
    return ExpectationOverride(
        code=code,
        title=title,
        window_days=0,
        owner_id="",
        feature_name="",
        duration_minutes=0,
        checksum="",
        freshness_hours=0,
        status=ExpectationOverrideStatus.PROPOSED,
    )


class ExpectationOverrideRule(Protocol):
    """A rule a expectation override must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationOverride) -> list[str]: ...


@dataclass
class ExpectationOverrideRequiredOwnerIdRule:
    message: str

    def check(self, item: ExpectationOverride) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationOverrideFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationOverride) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ExpectationOverrideRequiredFeatureNameRule:
    message: str

    def check(self, item: ExpectationOverride) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationOverrideDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationOverride) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ExpectationOverrideRequiredCodeRule:
    message: str

    def check(self, item: ExpectationOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationOverrideValidator:
    """Runs every rule of a expectation override."""

    rules: list[ExpectationOverrideRule]

    def validate(self, item: ExpectationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_override_validator() -> ExpectationOverrideValidator:
    return ExpectationOverrideValidator(
        rules=[ExpectationOverrideRequiredOwnerIdRule(message="expectation override needs a value"), ExpectationOverrideFreshnessHoursRangeRule(min=120, max=1000), ExpectationOverrideRequiredFeatureNameRule(message="expectation override needs a value"), ExpectationOverrideCodePrefixRule(prefix="OPS"), ExpectationOverrideDurationMinutesRangeRule(min=32, max=64), ExpectationOverrideRequiredCodeRule(message="expectation override needs this field")],
    )


class ExpectationOverrideStore(Protocol):
    """Keeps expectation overrides by code."""

    def find(self, code: str) -> ExpectationOverride | None: ...

    def save(self, item: ExpectationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationOverride]: ...


@dataclass
class MemoryExpectationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationOverride]
    order: list[str]

    def find(self, code: str) -> ExpectationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationOverride) -> None:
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

    def list(self) -> list[ExpectationOverride]:
        out: list[ExpectationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_override_store() -> ExpectationOverrideStore:
    return MemoryExpectationOverrideStore(items={}, order=[])


@dataclass
class CachedExpectationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationOverrideStore
    entries: dict[str, ExpectationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationOverride]:
        return self.inner.list()


def new_cached_expectation_override_store(
    inner: MemoryExpectationOverrideStore,
    ttl: int,
    clock: Clock,
) -> ExpectationOverrideStore:
    return CachedExpectationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationOverrideQuery:
    """Selects expectation overrides. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationOverride]) -> list[ExpectationOverride]:
        matched: list[ExpectationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_overrides(
    store: ExpectationOverrideStore,
    query: ExpectationOverrideQuery,
) -> list[ExpectationOverride]:
    return query.apply(store.list())


class ExpectationOverrideAdjuster(Protocol):
    """One step of the expectation override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationOverride, value: float) -> float: ...


@dataclass
class ExpectationOverrideWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ExpectationOverride, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedExpectationOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleExpectationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExpectationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExpectationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExpectationOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExpectationOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationOverrideEngine:
    """Runs the expectation override steps in order and keeps a trace of each."""

    steps: list[ExpectationOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationOverride) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ExpectationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_override_engine(flags: Registry) -> ExpectationOverrideEngine:
    return ExpectationOverrideEngine(
        steps=[ExpectationOverrideWindowDaysOffsetAdjuster(weight=1.78), FlaggedExpectationOverrideAdjuster(flags=flags, flag="expectation-override-manual", percent=0.5), TitleExpectationOverrideAdjuster(factors={"west": 0.74, "retail": 0.76, "north": 1.3}), RoundingExpectationOverrideAdjuster(step=0.25), CapExpectationOverrideAdjuster(cap=35770.0), PercentExpectationOverrideAdjuster(percent=-15.2)],
        trace=[],
        floor=2.9,
        ceiling=93315.1,
    )


@dataclass
class ExpectationOverrideView:
    """How screens and exports show a expectation override."""

    code: str
    title_text: str
    window_days_text: str
    owner_id_text: str
    feature_name: str
    duration_minutes: str
    checksum: str
    freshness_hours: str
    status_label: str


def to_expectation_override_view(item: ExpectationOverride) -> ExpectationOverrideView:
    return ExpectationOverrideView(
        code=item.code,
        title_text=truncate(item.title, 80),
        window_days_text=str(item.window_days),
        owner_id_text=item.owner_id,
        feature_name=item.feature_name,
        duration_minutes=str(item.duration_minutes),
        checksum=item.checksum,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_override_views(items: list[ExpectationOverride]) -> list[ExpectationOverrideView]:
    views: list[ExpectationOverrideView] = []
    for item in items:
        views.append(to_expectation_override_view(item))
    return views


def sum_expectation_override_view(view: ExpectationOverrideView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_window_days) + float(parsed_duration_minutes) + float(parsed_freshness_hours)


def normalize_expectation_override_code(code: str) -> str:
    """Puts a expectation override code in its canonical EO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EO-"):
        return clean
    return f"EO-{clean.replace(' ', '-')}"


def probe_expectation_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_expectation_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
