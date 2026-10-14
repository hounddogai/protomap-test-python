"""Masking rule preferences: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MaskingRulePreferenceStatus(StrEnum):
    """Where a masking rule preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MaskingRulePreference:
    """One masking rule preference, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    timezone: str
    checksum: str
    score: float
    status: MaskingRulePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRulePreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MaskingRulePreferenceStatus) -> bool:
        match self.status:
            case MaskingRulePreferenceStatus.PROPOSED:
                match next_:
                    case MaskingRulePreferenceStatus.APPROVED | MaskingRulePreferenceStatus.REJECTED:
                        return True
                return False
            case MaskingRulePreferenceStatus.APPROVED:
                match next_:
                    case MaskingRulePreferenceStatus.REJECTED:
                        return True
                return False
            case MaskingRulePreferenceStatus.REJECTED:
                return next_ == MaskingRulePreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: MaskingRulePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> MaskingRulePreference:
        return MaskingRulePreference(
            code=self.code,
            name=self.name,
            active=self.active,
            timezone=self.timezone,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_preference(code: str, name: str) -> MaskingRulePreference:
    """Starts a masking rule preference in status proposed."""
    return MaskingRulePreference(
        code=code,
        name=name,
        active=False,
        timezone="",
        checksum="",
        score=0.0,
        status=MaskingRulePreferenceStatus.PROPOSED,
    )


class MaskingRulePreferenceRule(Protocol):
    """A rule a masking rule preference must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRulePreference) -> list[str]: ...


@dataclass
class MaskingRulePreferenceChecksumLengthRule:
    max_length: int

    def check(self, item: MaskingRulePreference) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRulePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRulePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRulePreferenceRequiredChecksumRule:
    message: str

    def check(self, item: MaskingRulePreference) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRulePreferenceScoreRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRulePreference) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRulePreferenceNameLengthRule:
    max_length: int

    def check(self, item: MaskingRulePreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRulePreferenceRequiredCodeRule:
    message: str

    def check(self, item: MaskingRulePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRulePreferenceValidator:
    """Runs every rule of a masking rule preference."""

    rules: list[MaskingRulePreferenceRule]

    def validate(self, item: MaskingRulePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRulePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRulePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_preference_validator() -> MaskingRulePreferenceValidator:
    return MaskingRulePreferenceValidator(
        rules=[MaskingRulePreferenceChecksumLengthRule(max_length=64), MaskingRulePreferenceCodeLengthRule(max_length=3600), MaskingRulePreferenceRequiredChecksumRule(message="masking rule preference needs an entry"), MaskingRulePreferenceScoreRangeRule(min=3.1, max=4270.6), MaskingRulePreferenceNameLengthRule(max_length=80), MaskingRulePreferenceRequiredCodeRule(message="masking rule preference needs an entry")],
    )


class MaskingRulePreferenceStore(Protocol):
    """Keeps masking rule preferences by code."""

    def find(self, code: str) -> MaskingRulePreference | None: ...

    def save(self, item: MaskingRulePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRulePreference]: ...


@dataclass
class MemoryMaskingRulePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRulePreference]
    order: list[str]

    def find(self, code: str) -> MaskingRulePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRulePreference) -> None:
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

    def list(self) -> list[MaskingRulePreference]:
        out: list[MaskingRulePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_preference_store() -> MaskingRulePreferenceStore:
    return MemoryMaskingRulePreferenceStore(items={}, order=[])


@dataclass
class CachedMaskingRulePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRulePreferenceStore
    entries: dict[str, MaskingRulePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRulePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRulePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRulePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRulePreference]:
        return self.inner.list()


def new_cached_masking_rule_preference_store(
    inner: MemoryMaskingRulePreferenceStore,
    ttl: int,
    clock: Clock,
) -> MaskingRulePreferenceStore:
    return CachedMaskingRulePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRulePreferenceQuery:
    """Selects masking rule preferences. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRulePreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRulePreference]) -> list[MaskingRulePreference]:
        matched: list[MaskingRulePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_preferences(
    store: MaskingRulePreferenceStore,
    query: MaskingRulePreferenceQuery,
) -> list[MaskingRulePreference]:
    return query.apply(store.list())


class MaskingRulePreferenceStep(Protocol):
    """One step of the masking rule preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRulePreference, value: float) -> float: ...


@dataclass
class CapMaskingRulePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRulePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameMaskingRulePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MaskingRulePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMaskingRulePreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRulePreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRulePreferenceScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: MaskingRulePreference, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentMaskingRulePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRulePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMaskingRulePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRulePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRulePreferenceEngine:
    """Runs the masking rule preference steps in order and keeps a trace of each."""

    steps: list[MaskingRulePreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRulePreference) -> float:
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

    def evaluate_all(self, items: list[MaskingRulePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_preference_engine(flags: Registry) -> MaskingRulePreferenceEngine:
    return MaskingRulePreferenceEngine(
        steps=[CapMaskingRulePreferenceAdjuster(cap=42014.0), NameMaskingRulePreferenceAdjuster(factors={"south": 1.03, "north": 1.05, "west": 0.93}), FlaggedMaskingRulePreferenceAdjuster(flags=flags, flag="masking-rule-preference-regional", percent=4.8), MaskingRulePreferenceScoreOffsetAdjuster(weight=1.17), PercentMaskingRulePreferenceAdjuster(percent=-15.2), RoundingMaskingRulePreferenceAdjuster(step=0.25)],
        trace=[],
        floor=1.9,
        ceiling=83051.0,
    )


@dataclass
class MaskingRulePreferenceManager:
    """Moves masking rule preferences through their life cycle and keeps a journal of what it did."""

    store: MaskingRulePreferenceStore
    validator: MaskingRulePreferenceValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRulePreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRulePreferenceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRulePreferenceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule preference {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_masking_rule_preference_manager(
    store: MaskingRulePreferenceStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRulePreferenceManager:
    return MaskingRulePreferenceManager(
        store=store,
        validator=default_masking_rule_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_preference_engine(flags),
    )


def masking_rule_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_masking_rule_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
