"""Glossary term profiles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlossaryTermProfileStatus(StrEnum):
    """Where a glossary term profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermProfile:
    """A glossary term profile. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    reviewer: str
    starts_at: int
    schema_version: int
    revision: int
    timezone: str
    checksum: str
    drift: float
    status: GlossaryTermProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermProfileStatus) -> bool:
        match self.status:
            case GlossaryTermProfileStatus.REQUESTED:
                match next_:
                    case GlossaryTermProfileStatus.GRANTED | GlossaryTermProfileStatus.REVOKED:
                        return True
                return False
            case GlossaryTermProfileStatus.GRANTED:
                return next_ == GlossaryTermProfileStatus.REVOKED or next_ == GlossaryTermProfileStatus.EXPIRED
            case GlossaryTermProfileStatus.REVOKED:
                match next_:
                    case GlossaryTermProfileStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.drift * float(self.starts_at), 2)

    def copy(self) -> GlossaryTermProfile:
        return GlossaryTermProfile(
            code=self.code,
            name=self.name,
            cost=self.cost,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            revision=self.revision,
            timezone=self.timezone,
            checksum=self.checksum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_profile(code: str, name: str) -> GlossaryTermProfile:
    """Starts a glossary term profile in status requested."""
    return GlossaryTermProfile(
        code=code,
        name=name,
        cost=0.0,
        reviewer="",
        starts_at=0,
        schema_version=0,
        revision=0,
        timezone="",
        checksum="",
        drift=0.0,
        status=GlossaryTermProfileStatus.REQUESTED,
    )


class GlossaryTermProfileRule(Protocol):
    """A rule a glossary term profile must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermProfile) -> list[str]: ...


@dataclass
class GlossaryTermProfileReviewerLengthRule:
    max_length: int

    def check(self, item: GlossaryTermProfile) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermProfileStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermProfile) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermProfileNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermProfileCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermProfileValidator:
    """Runs every rule of a glossary term profile."""

    rules: list[GlossaryTermProfileRule]

    def validate(self, item: GlossaryTermProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_profile_validator() -> GlossaryTermProfileValidator:
    return GlossaryTermProfileValidator(
        rules=[GlossaryTermProfileReviewerLengthRule(max_length=16), GlossaryTermProfileStartsAtRangeRule(min=16, max=64), GlossaryTermProfileNameLengthRule(max_length=32), GlossaryTermProfileCodeLengthRule(max_length=3600)],
    )


class GlossaryTermProfileStore(Protocol):
    """Keeps glossary term profiles by code."""

    def find(self, code: str) -> GlossaryTermProfile | None: ...

    def save(self, item: GlossaryTermProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermProfile]: ...


@dataclass
class MemoryGlossaryTermProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermProfile]
    order: list[str]

    def find(self, code: str) -> GlossaryTermProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermProfile) -> None:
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

    def list(self) -> list[GlossaryTermProfile]:
        out: list[GlossaryTermProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_profile_store() -> GlossaryTermProfileStore:
    return MemoryGlossaryTermProfileStore(items={}, order=[])


@dataclass
class CachedGlossaryTermProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermProfileStore
    entries: dict[str, GlossaryTermProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermProfile]:
        return self.inner.list()


def new_cached_glossary_term_profile_store(
    inner: MemoryGlossaryTermProfileStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermProfileStore:
    return CachedGlossaryTermProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermProfileQuery:
    """Selects glossary term profiles. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermProfile]) -> list[GlossaryTermProfile]:
        matched: list[GlossaryTermProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_profiles(
    store: GlossaryTermProfileStore,
    query: GlossaryTermProfileQuery,
) -> list[GlossaryTermProfile]:
    return query.apply(store.list())


class GlossaryTermProfileFactor(Protocol):
    """One step of the glossary term profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermProfile, value: float) -> float: ...


@dataclass
class PercentGlossaryTermProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameGlossaryTermProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlossaryTermProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlossaryTermProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermProfileEngine:
    """Runs the glossary term profile steps in order and keeps a trace of each."""

    steps: list[GlossaryTermProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermProfile) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_profile_engine(flags: Registry) -> GlossaryTermProfileEngine:
    return GlossaryTermProfileEngine(
        steps=[PercentGlossaryTermProfileAdjuster(percent=0.4), MinimumGlossaryTermProfileAdjuster(minimum=10.4), NameGlossaryTermProfileAdjuster(factors={"north": 0.86, "central": 1.16, "retail": 1.24}), CapGlossaryTermProfileAdjuster(cap=17979.0), FlaggedGlossaryTermProfileAdjuster(flags=flags, flag="glossary-term-profile-primary", percent=2.0)],
        trace=[],
        floor=5.0,
        ceiling=9971.8,
    )


@dataclass
class GlossaryTermProfileCoordinator:
    """Moves glossary term profiles through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermProfileStore
    validator: GlossaryTermProfileValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermProfileStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermProfileStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term profile {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_glossary_term_profile_coordinator(
    store: GlossaryTermProfileStore,
    clock: Clock,
    flags: Registry,
) -> GlossaryTermProfileCoordinator:
    return GlossaryTermProfileCoordinator(
        store=store,
        validator=default_glossary_term_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_profile_engine(flags),
    )


def glossary_term_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_glossary_term_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def glossary_term_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def glossary_term_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
