"""Strict certification profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class StrictCertificationProfileStatus(StrEnum):
    """Where a strict certification profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictCertificationProfile:
    """The record of a strict certification profile and its current status."""

    code: str
    label: str
    retries: int
    created_at: int
    sequence: int
    unit: str
    owner_team: str
    status: StrictCertificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCertificationProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictCertificationProfileStatus) -> bool:
        match self.status:
            case StrictCertificationProfileStatus.DRAFT:
                match next_:
                    case StrictCertificationProfileStatus.SUSPENDED:
                        return True
                return False
            case StrictCertificationProfileStatus.PENDING:
                return next_ == StrictCertificationProfileStatus.CLOSED
            case StrictCertificationProfileStatus.ACTIVE:
                return next_ == StrictCertificationProfileStatus.SUSPENDED or next_ == StrictCertificationProfileStatus.CLOSED
            case StrictCertificationProfileStatus.SUSPENDED:
                return next_ == StrictCertificationProfileStatus.CLOSED
        return False

    def move_to(self, next_: StrictCertificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict certification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) - float(self.created_at), 2)

    def copy(self) -> StrictCertificationProfile:
        return StrictCertificationProfile(
            code=self.code,
            label=self.label,
            retries=self.retries,
            created_at=self.created_at,
            sequence=self.sequence,
            unit=self.unit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_certification_profile(code: str, label: str) -> StrictCertificationProfile:
    """Starts a strict certification profile in status draft."""
    return StrictCertificationProfile(
        code=code,
        label=label,
        retries=0,
        created_at=0,
        sequence=0,
        unit="",
        owner_team="",
        status=StrictCertificationProfileStatus.DRAFT,
    )


class StrictCertificationProfileRule(Protocol):
    """A rule a strict certification profile must pass. Check returns its problems, or none."""

    def check(self, item: StrictCertificationProfile) -> list[str]: ...


@dataclass
class StrictCertificationProfileUnitLengthRule:
    max_length: int

    def check(self, item: StrictCertificationProfile) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCertificationProfileSequenceRangeRule:
    min: int
    max: int

    def check(self, item: StrictCertificationProfile) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class StrictCertificationProfileRequiredOwnerTeamRule:
    message: str

    def check(self, item: StrictCertificationProfile) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCertificationProfileCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictCertificationProfile) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class StrictCertificationProfileOwnerTeamLengthRule:
    max_length: int

    def check(self, item: StrictCertificationProfile) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCertificationProfileValidator:
    """Runs every rule of a strict certification profile."""

    rules: list[StrictCertificationProfileRule]

    def validate(self, item: StrictCertificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCertificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCertificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_certification_profile_validator() -> StrictCertificationProfileValidator:
    return StrictCertificationProfileValidator(
        rules=[StrictCertificationProfileUnitLengthRule(max_length=86400), StrictCertificationProfileSequenceRangeRule(min=16, max=3600), StrictCertificationProfileRequiredOwnerTeamRule(message="strict certification profile needs a value"), StrictCertificationProfileCreatedAtRangeRule(min=16, max=32), StrictCertificationProfileOwnerTeamLengthRule(max_length=16)],
    )


class StrictCertificationProfileStore(Protocol):
    """Keeps strict certification profiles by code."""

    def find(self, code: str) -> StrictCertificationProfile | None: ...

    def save(self, item: StrictCertificationProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCertificationProfile]: ...


@dataclass
class MemoryStrictCertificationProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCertificationProfile]
    order: list[str]

    def find(self, code: str) -> StrictCertificationProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCertificationProfile) -> None:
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

    def list(self) -> list[StrictCertificationProfile]:
        out: list[StrictCertificationProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_certification_profile_store() -> StrictCertificationProfileStore:
    return MemoryStrictCertificationProfileStore(items={}, order=[])


@dataclass
class CachedStrictCertificationProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCertificationProfileStore
    entries: dict[str, StrictCertificationProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCertificationProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCertificationProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCertificationProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCertificationProfile]:
        return self.inner.list()


def new_cached_strict_certification_profile_store(
    inner: MemoryStrictCertificationProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictCertificationProfileStore:
    return CachedStrictCertificationProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCertificationProfileQuery:
    """Selects strict certification profiles. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCertificationProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCertificationProfile]) -> list[StrictCertificationProfile]:
        matched: list[StrictCertificationProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_certification_profiles(
    store: StrictCertificationProfileStore,
    query: StrictCertificationProfileQuery,
) -> list[StrictCertificationProfile]:
    return query.apply(store.list())


class StrictCertificationProfileFactor(Protocol):
    """One step of the strict certification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCertificationProfile, value: float) -> float: ...


@dataclass
class FlaggedStrictCertificationProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictCertificationProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictCertificationProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictCertificationProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStrictCertificationProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictCertificationProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictCertificationProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictCertificationProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitStrictCertificationProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: StrictCertificationProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictCertificationProfileEngine:
    """Runs the strict certification profile steps in order and keeps a trace of each."""

    steps: list[StrictCertificationProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictCertificationProfile) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictCertificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_certification_profile_engine(flags: Registry) -> StrictCertificationProfileEngine:
    return StrictCertificationProfileEngine(
        steps=[FlaggedStrictCertificationProfileAdjuster(flags=flags, flag="strict-certification-profile-tiered", percent=5.7), RoundingStrictCertificationProfileAdjuster(step=5.0), MinimumStrictCertificationProfileAdjuster(minimum=46.5), PercentStrictCertificationProfileAdjuster(percent=19.3), UnitStrictCertificationProfileAdjuster(factors={"online": 1.03, "west": 0.81, "central": 0.8})],
        trace=[],
        floor=4.2,
        ceiling=81072.3,
    )


@dataclass
class StrictCertificationProfileView:
    """How screens and exports show a strict certification profile."""

    code: str
    label_text: str
    retries: str
    created_at: str
    sequence: str
    unit: str
    owner_team: str
    status_label: str


def to_strict_certification_profile_view(item: StrictCertificationProfile) -> StrictCertificationProfileView:
    return StrictCertificationProfileView(
        code=item.code,
        label_text=item.label,
        retries=str(item.retries),
        created_at=str(item.created_at),
        sequence=str(item.sequence),
        unit=item.unit,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_strict_certification_profile_views(
    items: list[StrictCertificationProfile],
) -> list[StrictCertificationProfileView]:
    views: list[StrictCertificationProfileView] = []
    for item in items:
        views.append(to_strict_certification_profile_view(item))
    return views


def sum_strict_certification_profile_view(view: StrictCertificationProfileView) -> float:
    parsed_retries = int(view.retries)
    parsed_created_at = int(view.created_at)
    parsed_sequence = int(view.sequence)
    return float(parsed_retries) + float(parsed_created_at) + float(parsed_sequence)


@dataclass
class StrictCertificationProfileDesk:
    """Moves strict certification profiles through their life cycle and keeps a journal of what it did."""

    store: StrictCertificationProfileStore
    validator: StrictCertificationProfileValidator
    clock: Clock
    journal: list[str]
    engine: StrictCertificationProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict certification profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCertificationProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict certification profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCertificationProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict certification profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_certification_profile_desk(
    store: StrictCertificationProfileStore,
    clock: Clock,
    flags: Registry,
) -> StrictCertificationProfileDesk:
    return StrictCertificationProfileDesk(
        store=store,
        validator=default_strict_certification_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_certification_profile_engine(flags),
    )


def normalize_strict_certification_profile_code(code: str) -> str:
    """Puts a strict certification profile code in its canonical SCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCP-"):
        return clean
    return f"SCP-{clean.replace(' ', '-')}"


def strict_certification_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_strict_certification_profile(score: float) -> str:
    """Names the band a strict certification profile score falls in."""
    if score < 10.0:
        return "elevated"
    if score < 20.5:
        return "low"
    if score < 40.4:
        return "ok"
    return "medium"


def strict_certification_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
