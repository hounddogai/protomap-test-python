"""Profile summaries: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.threshold.profile_ledger import ProfileLedger
from acme_data.domains.quality.profile.threshold.profile_reservation import profile_reservation_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ProfileSummaryStatus(StrEnum):
    """Where a profile summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ProfileSummary:
    """A profile summary. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    active: bool
    visible: bool
    score: float
    status: ProfileSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ProfileSummaryStatus) -> bool:
        match self.status:
            case ProfileSummaryStatus.PLANNED:
                return next_ == ProfileSummaryStatus.IN_PROGRESS or next_ == ProfileSummaryStatus.COMPLETED
            case ProfileSummaryStatus.SCHEDULED:
                match next_:
                    case ProfileSummaryStatus.CANCELLED:
                        return True
                return False
            case ProfileSummaryStatus.IN_PROGRESS:
                return next_ == ProfileSummaryStatus.CANCELLED
            case ProfileSummaryStatus.COMPLETED:
                return next_ == ProfileSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: ProfileSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ProfileSummary:
        return ProfileSummary(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            active=self.active,
            visible=self.visible,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_summary(code: str, title: str) -> ProfileSummary:
    """Starts a profile summary in status planned."""
    return ProfileSummary(
        code=code,
        title=title,
        owner_id="",
        active=False,
        visible=False,
        score=0.0,
        status=ProfileSummaryStatus.PLANNED,
    )


class ProfileSummaryRule(Protocol):
    """A rule a profile summary must pass. Check returns its problems, or none."""

    def check(self, item: ProfileSummary) -> list[str]: ...


@dataclass
class ProfileSummaryActiveGuardRule:
    limit: float

    def check(self, item: ProfileSummary) -> list[str]:
        if item.active and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while active"]
        return []


@dataclass
class ProfileSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ProfileSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ProfileSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileSummaryTitleLengthRule:
    max_length: int

    def check(self, item: ProfileSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileSummaryRequiredTitleRule:
    message: str

    def check(self, item: ProfileSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileSummaryScoreRangeRule:
    min: float
    max: float

    def check(self, item: ProfileSummary) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileSummaryValidator:
    """Runs every rule of a profile summary."""

    rules: list[ProfileSummaryRule]

    def validate(self, item: ProfileSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_summary_validator() -> ProfileSummaryValidator:
    return ProfileSummaryValidator(
        rules=[ProfileSummaryActiveGuardRule(limit=0.9), ProfileSummaryCodePrefixRule(prefix="ACM"), ProfileSummaryCodeLengthRule(max_length=32), ProfileSummaryTitleLengthRule(max_length=3600), ProfileSummaryRequiredTitleRule(message="profile summary needs this field"), ProfileSummaryScoreRangeRule(min=3.1, max=1606.4)],
    )


class ProfileSummaryStore(Protocol):
    """Keeps profile summaries by code."""

    def find(self, code: str) -> ProfileSummary | None: ...

    def save(self, item: ProfileSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileSummary]: ...


@dataclass
class MemoryProfileSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileSummary]
    order: list[str]

    def find(self, code: str) -> ProfileSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileSummary) -> None:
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

    def list(self) -> list[ProfileSummary]:
        out: list[ProfileSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_summary_store() -> ProfileSummaryStore:
    return MemoryProfileSummaryStore(items={}, order=[])


@dataclass
class CachedProfileSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileSummaryStore
    entries: dict[str, ProfileSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileSummary]:
        return self.inner.list()


def new_cached_profile_summary_store(
    inner: MemoryProfileSummaryStore,
    ttl: int,
    clock: Clock,
) -> ProfileSummaryStore:
    return CachedProfileSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileSummaryQuery:
    """Selects profile summaries. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileSummary]) -> list[ProfileSummary]:
        matched: list[ProfileSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_summaries(store: ProfileSummaryStore, query: ProfileSummaryQuery) -> list[ProfileSummary]:
    return query.apply(store.list())


class ProfileSummaryFactor(Protocol):
    """One step of the profile summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileSummary, value: float) -> float: ...


@dataclass
class FlaggedProfileSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumProfileSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleProfileSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ProfileSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingProfileSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentProfileSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapProfileSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ProfileSummaryEngine:
    """Runs the profile summary steps in order and keeps a trace of each."""

    steps: list[ProfileSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileSummary) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ProfileSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_summary_engine(flags: Registry) -> ProfileSummaryEngine:
    return ProfileSummaryEngine(
        steps=[FlaggedProfileSummaryAdjuster(flags=flags, flag="profile-summary-legacy", percent=-1.5), MinimumProfileSummaryAdjuster(minimum=15.8), TitleProfileSummaryAdjuster(factors={"south": 0.9, "west": 1.31}), RoundingProfileSummaryAdjuster(step=1.0), PercentProfileSummaryAdjuster(percent=-16.7), CapProfileSummaryAdjuster(cap=17709.0)],
        trace=[],
        floor=4.8,
        ceiling=26266.7,
    )


@dataclass
class ProfileSummaryCoordinator:
    """Moves profile summaries through their life cycle and keeps a journal of what it did."""

    store: ProfileSummaryStore
    validator: ProfileSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ProfileSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile summary {code} not found")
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


def new_profile_summary_coordinator(
    store: ProfileSummaryStore,
    clock: Clock,
    flags: Registry,
) -> ProfileSummaryCoordinator:
    return ProfileSummaryCoordinator(
        store=store,
        validator=default_profile_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_summary_engine(flags),
    )


def profile_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_profile_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_profile_ledgers_for_summary(items: list[ProfileLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_profile_summaries_from_ledger(items: list[ProfileLedger]) -> list[ProfileSummary]:
    out: list[ProfileSummary] = []
    for item in items:
        derived = new_profile_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_profile_summary(item: ProfileSummary) -> str:
    return profile_reservation_bucket(item.measured_value())
