"""Profile exceptions: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.schedule.profile_schedule import ProfileSchedule
from acme_data.domains.quality.profile.schedule.rolling_profile_audit import normalize_rolling_profile_audit_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ProfileExceptionStatus(StrEnum):
    """Where a profile exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ProfileException:
    """One profile exception, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    sample_rate: float
    updated_at: int
    status: ProfileExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ProfileExceptionStatus) -> bool:
        match self.status:
            case ProfileExceptionStatus.PLANNED:
                return next_ == ProfileExceptionStatus.SCHEDULED or next_ == ProfileExceptionStatus.IN_PROGRESS
            case ProfileExceptionStatus.SCHEDULED:
                return next_ == ProfileExceptionStatus.CANCELLED
            case ProfileExceptionStatus.IN_PROGRESS:
                return next_ == ProfileExceptionStatus.CANCELLED
            case ProfileExceptionStatus.COMPLETED:
                match next_:
                    case ProfileExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(self.sample_rate * float(self.updated_at), 2)

    def copy(self) -> ProfileException:
        return ProfileException(
            code=self.code,
            label=self.label,
            visible=self.visible,
            sample_rate=self.sample_rate,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_exception(code: str, label: str) -> ProfileException:
    """Starts a profile exception in status planned."""
    return ProfileException(
        code=code,
        label=label,
        visible=False,
        sample_rate=0.0,
        updated_at=0,
        status=ProfileExceptionStatus.PLANNED,
    )


class ProfileExceptionRule(Protocol):
    """A rule a profile exception must pass. Check returns its problems, or none."""

    def check(self, item: ProfileException) -> list[str]: ...


@dataclass
class ProfileExceptionLabelLengthRule:
    max_length: int

    def check(self, item: ProfileException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileExceptionAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ProfileException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class ProfileExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ProfileException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileExceptionCodeLengthRule:
    max_length: int

    def check(self, item: ProfileException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileExceptionVisibleGuardRule:
    limit: float

    def check(self, item: ProfileException) -> list[str]:
        if item.visible and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class ProfileExceptionValidator:
    """Runs every rule of a profile exception."""

    rules: list[ProfileExceptionRule]

    def validate(self, item: ProfileException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_exception_validator() -> ProfileExceptionValidator:
    return ProfileExceptionValidator(
        rules=[ProfileExceptionLabelLengthRule(max_length=86400), ProfileExceptionAllowedLabelRule(allowed=[]), ProfileExceptionCodePrefixRule(prefix="X"), ProfileExceptionCodeLengthRule(max_length=80), ProfileExceptionVisibleGuardRule(limit=1.5)],
    )


class ProfileExceptionStore(Protocol):
    """Keeps profile exceptions by code."""

    def find(self, code: str) -> ProfileException | None: ...

    def save(self, item: ProfileException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileException]: ...


@dataclass
class MemoryProfileExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileException]
    order: list[str]

    def find(self, code: str) -> ProfileException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileException) -> None:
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

    def list(self) -> list[ProfileException]:
        out: list[ProfileException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_exception_store() -> ProfileExceptionStore:
    return MemoryProfileExceptionStore(items={}, order=[])


@dataclass
class CachedProfileExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileExceptionStore
    entries: dict[str, ProfileException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileException]:
        return self.inner.list()


def new_cached_profile_exception_store(
    inner: MemoryProfileExceptionStore,
    ttl: int,
    clock: Clock,
) -> ProfileExceptionStore:
    return CachedProfileExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileExceptionQuery:
    """Selects profile exceptions. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileException]) -> list[ProfileException]:
        matched: list[ProfileException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_exceptions(store: ProfileExceptionStore, query: ProfileExceptionQuery) -> list[ProfileException]:
    return query.apply(store.list())


class ProfileExceptionFactor(Protocol):
    """One step of the profile exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileException, value: float) -> float: ...


@dataclass
class MinimumProfileExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedProfileExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelProfileExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ProfileException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingProfileExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapProfileExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ProfileExceptionUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ProfileException, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class ProfileExceptionEngine:
    """Runs the profile exception steps in order and keeps a trace of each."""

    steps: list[ProfileExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ProfileException) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_profile_exception_engine(flags: Registry) -> ProfileExceptionEngine:
    return ProfileExceptionEngine(
        steps=[MinimumProfileExceptionAdjuster(minimum=13.5), FlaggedProfileExceptionAdjuster(flags=flags, flag="profile-exception-default", percent=-9.2), LabelProfileExceptionAdjuster(factors={"retail": 0.88}), RoundingProfileExceptionAdjuster(step=0.25), CapProfileExceptionAdjuster(cap=33125.0), ProfileExceptionUpdatedAtOffsetAdjuster(weight=1.24)],
        trace=[],
        floor=2.3,
        ceiling=63314.0,
    )


@dataclass
class ProfileExceptionView:
    """How screens and exports show a profile exception."""

    code: str
    label_text: str
    visible: str
    sample_rate_text: str
    updated_at: str
    status_label: str


def to_profile_exception_view(item: ProfileException) -> ProfileExceptionView:
    return ProfileExceptionView(
        code=truncate(item.code, 80),
        label_text=item.label,
        visible=f"{item.visible}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_profile_exception_views(items: list[ProfileException]) -> list[ProfileExceptionView]:
    views: list[ProfileExceptionView] = []
    for item in items:
        views.append(to_profile_exception_view(item))
    return views


def sum_profile_exception_view(view: ProfileExceptionView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_sample_rate + float(parsed_updated_at)


@dataclass
class ProfileExceptionDesk:
    """Moves profile exceptions through their life cycle and keeps a journal of what it did."""

    store: ProfileExceptionStore
    validator: ProfileExceptionValidator
    clock: Clock
    journal: list[str]
    engine: ProfileExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile exception {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_exception_desk(store: ProfileExceptionStore, clock: Clock, flags: Registry) -> ProfileExceptionDesk:
    return ProfileExceptionDesk(
        store=store,
        validator=default_profile_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_exception_engine(flags),
    )


def classify_profile_exception(score: float) -> str:
    """Names the band a profile exception score falls in."""
    if score < 8.4:
        return "medium"
    if score < 24.6:
        return "high"
    if score < 28.0:
        return "ok"
    if score < 31.2:
        return "low"
    return "critical"


def merge_profile_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21284.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21284.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_profile_schedules_for_exception(items: list[ProfileSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_profile_exceptions_from_schedule(items: list[ProfileSchedule]) -> list[ProfileException]:
    out: list[ProfileException] = []
    for item in items:
        derived = new_profile_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_profile_exception(item: ProfileException) -> str:
    return normalize_rolling_profile_audit_code(item.code)
