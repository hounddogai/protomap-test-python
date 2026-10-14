"""Tag policy preferences: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TagPolicyPreferenceStatus(StrEnum):
    """Where a tag policy preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyPreference:
    """One tag policy preference, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    bytes_scanned: int
    watermark: int
    status: TagPolicyPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyPreferenceStatus) -> bool:
        match self.status:
            case TagPolicyPreferenceStatus.IDLE:
                match next_:
                    case TagPolicyPreferenceStatus.WARMING | TagPolicyPreferenceStatus.STOPPED:
                        return True
                return False
            case TagPolicyPreferenceStatus.WARMING:
                return next_ == TagPolicyPreferenceStatus.READY or next_ == TagPolicyPreferenceStatus.STOPPED
            case TagPolicyPreferenceStatus.READY:
                return next_ == TagPolicyPreferenceStatus.STOPPED
            case TagPolicyPreferenceStatus.DRAINING:
                return next_ == TagPolicyPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: TagPolicyPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tag policy preference'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.bytes_scanned) * float(self.watermark), 2)

    def copy(self) -> TagPolicyPreference:
        return TagPolicyPreference(
            code=self.code,
            title=self.title,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_preference(code: str, title: str) -> TagPolicyPreference:
    """Starts a tag policy preference in status idle."""
    return TagPolicyPreference(
        code=code,
        title=title,
        description="",
        bytes_scanned=0,
        watermark=0,
        status=TagPolicyPreferenceStatus.IDLE,
    )


class TagPolicyPreferenceRule(Protocol):
    """A rule a tag policy preference must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyPreference) -> list[str]: ...


@dataclass
class TagPolicyPreferenceBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyPreference) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyPreferenceDescriptionLengthRule:
    max_length: int

    def check(self, item: TagPolicyPreference) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyPreferenceRequiredDescriptionRule:
    message: str

    def check(self, item: TagPolicyPreference) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyPreferenceValidator:
    """Runs every rule of a tag policy preference."""

    rules: list[TagPolicyPreferenceRule]

    def validate(self, item: TagPolicyPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_preference_validator() -> TagPolicyPreferenceValidator:
    return TagPolicyPreferenceValidator(
        rules=[TagPolicyPreferenceBytesScannedRangeRule(min=80, max=120), TagPolicyPreferenceCodePrefixRule(prefix="Q"), TagPolicyPreferenceDescriptionLengthRule(max_length=32), TagPolicyPreferenceRequiredDescriptionRule(message="tag policy preference needs an entry")],
    )


class TagPolicyPreferenceStore(Protocol):
    """Keeps tag policy preferences by code."""

    def find(self, code: str) -> TagPolicyPreference | None: ...

    def save(self, item: TagPolicyPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyPreference]: ...


@dataclass
class MemoryTagPolicyPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyPreference]
    order: list[str]

    def find(self, code: str) -> TagPolicyPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyPreference) -> None:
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

    def list(self) -> list[TagPolicyPreference]:
        out: list[TagPolicyPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_preference_store() -> TagPolicyPreferenceStore:
    return MemoryTagPolicyPreferenceStore(items={}, order=[])


@dataclass
class CachedTagPolicyPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyPreferenceStore
    entries: dict[str, TagPolicyPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyPreference]:
        return self.inner.list()


def new_cached_tag_policy_preference_store(
    inner: MemoryTagPolicyPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyPreferenceStore:
    return CachedTagPolicyPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyPreferenceQuery:
    """Selects tag policy preferences. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyPreference]) -> list[TagPolicyPreference]:
        matched: list[TagPolicyPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_preferences(
    store: TagPolicyPreferenceStore,
    query: TagPolicyPreferenceQuery,
) -> list[TagPolicyPreference]:
    return query.apply(store.list())


class TagPolicyPreferenceFactor(Protocol):
    """One step of the tag policy preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyPreference, value: float) -> float: ...


@dataclass
class CapTagPolicyPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleTagPolicyPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTagPolicyPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyPreferenceEngine:
    """Runs the tag policy preference steps in order and keeps a trace of each."""

    steps: list[TagPolicyPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TagPolicyPreference) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[TagPolicyPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tag_policy_preference_engine() -> TagPolicyPreferenceEngine:
    return TagPolicyPreferenceEngine(
        steps=[CapTagPolicyPreferenceAdjuster(cap=8842.0), TitleTagPolicyPreferenceAdjuster(factors={"central": 0.91}), PercentTagPolicyPreferenceAdjuster(percent=8.5)],
        trace=[],
        floor=3.8,
        ceiling=70823.6,
    )


@dataclass
class TagPolicyPreferenceDesk:
    """Moves tag policy preferences through their life cycle and keeps a journal of what it did."""

    store: TagPolicyPreferenceStore
    validator: TagPolicyPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy preference {code} not found")
        result = self.engine.price(item)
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


def new_tag_policy_preference_desk(store: TagPolicyPreferenceStore, clock: Clock) -> TagPolicyPreferenceDesk:
    return TagPolicyPreferenceDesk(
        store=store,
        validator=default_tag_policy_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_preference_engine(),
    )


def normalize_tag_policy_preference_code(code: str) -> str:
    """Puts a tag policy preference code in its canonical TPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPP-"):
        return clean
    return f"TPP-{clean.replace(' ', '-')}"


def tag_policy_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23465.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23465.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_tag_policy_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
