"""Adaptive classification profiles: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveClassificationProfileStatus(StrEnum):
    """Where a adaptive classification profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveClassificationProfile:
    """One adaptive classification profile, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    amount: float
    owner_id: str
    phone: str
    sequence: int
    status: AdaptiveClassificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveClassificationProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveClassificationProfileStatus) -> bool:
        match self.status:
            case AdaptiveClassificationProfileStatus.REQUESTED:
                match next_:
                    case AdaptiveClassificationProfileStatus.REVOKED:
                        return True
                return False
            case AdaptiveClassificationProfileStatus.GRANTED:
                match next_:
                    case AdaptiveClassificationProfileStatus.REVOKED | AdaptiveClassificationProfileStatus.EXPIRED:
                        return True
                return False
            case AdaptiveClassificationProfileStatus.REVOKED:
                return next_ == AdaptiveClassificationProfileStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveClassificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive classification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(float(self.sequence) * self.amount, 2)

    def copy(self) -> AdaptiveClassificationProfile:
        return AdaptiveClassificationProfile(
            code=self.code,
            name=self.name,
            segment=self.segment,
            amount=self.amount,
            owner_id=self.owner_id,
            phone=self.phone,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_classification_profile(code: str, name: str) -> AdaptiveClassificationProfile:
    """Starts a adaptive classification profile in status requested."""
    return AdaptiveClassificationProfile(
        code=code,
        name=name,
        segment="",
        amount=0.0,
        owner_id="",
        phone="",
        sequence=0,
        status=AdaptiveClassificationProfileStatus.REQUESTED,
    )


class AdaptiveClassificationProfileRule(Protocol):
    """A rule a adaptive classification profile must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveClassificationProfile) -> list[str]: ...


@dataclass
class AdaptiveClassificationProfileRequiredSegmentRule:
    message: str

    def check(self, item: AdaptiveClassificationProfile) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveClassificationProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveClassificationProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class AdaptiveClassificationProfileNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveClassificationProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveClassificationProfileSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveClassificationProfile) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveClassificationProfileRequiredNameRule:
    message: str

    def check(self, item: AdaptiveClassificationProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveClassificationProfileCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveClassificationProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveClassificationProfileValidator:
    """Runs every rule of a adaptive classification profile."""

    rules: list[AdaptiveClassificationProfileRule]

    def validate(self, item: AdaptiveClassificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveClassificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveClassificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_classification_profile_validator() -> AdaptiveClassificationProfileValidator:
    return AdaptiveClassificationProfileValidator(
        rules=[AdaptiveClassificationProfileRequiredSegmentRule(message="adaptive classification profile needs an entry"), AdaptiveClassificationProfileAllowedCodeRule(allowed=["seasonal", "seasonal", "default"]), AdaptiveClassificationProfileNameLengthRule(max_length=32), AdaptiveClassificationProfileSequenceRangeRule(min=120, max=120), AdaptiveClassificationProfileRequiredNameRule(message="adaptive classification profile needs a value"), AdaptiveClassificationProfileCodePrefixRule(prefix="Q")],
    )


class AdaptiveClassificationProfileStore(Protocol):
    """Keeps adaptive classification profiles by code."""

    def find(self, code: str) -> AdaptiveClassificationProfile | None: ...

    def save(self, item: AdaptiveClassificationProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveClassificationProfile]: ...


@dataclass
class MemoryAdaptiveClassificationProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveClassificationProfile]
    order: list[str]

    def find(self, code: str) -> AdaptiveClassificationProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveClassificationProfile) -> None:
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

    def list(self) -> list[AdaptiveClassificationProfile]:
        out: list[AdaptiveClassificationProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_classification_profile_store() -> AdaptiveClassificationProfileStore:
    return MemoryAdaptiveClassificationProfileStore(items={}, order=[])


@dataclass
class CachedAdaptiveClassificationProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveClassificationProfileStore
    entries: dict[str, AdaptiveClassificationProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveClassificationProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveClassificationProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveClassificationProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveClassificationProfile]:
        return self.inner.list()


def new_cached_adaptive_classification_profile_store(
    inner: MemoryAdaptiveClassificationProfileStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveClassificationProfileStore:
    return CachedAdaptiveClassificationProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveClassificationProfileQuery:
    """Selects adaptive classification profiles. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveClassificationProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveClassificationProfile]) -> list[AdaptiveClassificationProfile]:
        matched: list[AdaptiveClassificationProfile] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_classification_profiles(
    store: AdaptiveClassificationProfileStore,
    query: AdaptiveClassificationProfileQuery,
) -> list[AdaptiveClassificationProfile]:
    return query.apply(store.list())


class AdaptiveClassificationProfileAdjuster(Protocol):
    """One step of the adaptive classification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveClassificationProfile, value: float) -> float: ...


@dataclass
class SegmentAdaptiveClassificationProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveClassificationProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveClassificationProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveClassificationProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveClassificationProfileSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: AdaptiveClassificationProfile, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class MinimumAdaptiveClassificationProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveClassificationProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveClassificationProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveClassificationProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveClassificationProfileEngine:
    """Runs the adaptive classification profile steps in order and keeps a trace of each."""

    steps: list[AdaptiveClassificationProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveClassificationProfile) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveClassificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_classification_profile_engine() -> AdaptiveClassificationProfileEngine:
    return AdaptiveClassificationProfileEngine(
        steps=[SegmentAdaptiveClassificationProfileAdjuster(factors={"east": 0.89}), TieredAdaptiveClassificationProfileAdjuster(bounds=[240.0, 8212.0, 8503.0], rates=[1.02, 1.14, 0.97]), AdaptiveClassificationProfileSequenceOffsetAdjuster(weight=0.81), MinimumAdaptiveClassificationProfileAdjuster(minimum=4.4), RoundingAdaptiveClassificationProfileAdjuster(step=5.0)],
        trace=[],
        floor=0.1,
        ceiling=21242.9,
    )


@dataclass
class AdaptiveClassificationProfileReport:
    """Totals of adaptive classification profiles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_adaptive_classification_profile_report(
    title: str,
    items: list[AdaptiveClassificationProfile],
    clock: Clock,
) -> AdaptiveClassificationProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveClassificationProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveClassificationProfileManager:
    """Moves adaptive classification profiles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveClassificationProfileStore
    validator: AdaptiveClassificationProfileValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveClassificationProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive classification profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveClassificationProfileStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive classification profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveClassificationProfileStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive classification profile {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_classification_profile_manager(
    store: AdaptiveClassificationProfileStore,
    clock: Clock,
) -> AdaptiveClassificationProfileManager:
    return AdaptiveClassificationProfileManager(
        store=store,
        validator=default_adaptive_classification_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_classification_profile_engine(),
    )


def probe_adaptive_classification_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-classification-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_classification_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73153.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73153.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_classification_profile_code(code: str) -> str:
    """Puts a adaptive classification profile code in its canonical ACP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACP-"):
        return clean
    return f"ACP-{clean.replace(' ', '-')}"
