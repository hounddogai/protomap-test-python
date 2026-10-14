"""Default measure profiles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultMeasureProfileStatus(StrEnum):
    """Where a default measure profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultMeasureProfile:
    """One default measure profile, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    external_ref: str
    ratio: float
    sequence: int
    version: int
    active: bool
    attributes: dict[str, str]
    status: DefaultMeasureProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMeasureProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultMeasureProfileStatus) -> bool:
        match self.status:
            case DefaultMeasureProfileStatus.IDLE:
                return next_ == DefaultMeasureProfileStatus.STOPPED
            case DefaultMeasureProfileStatus.WARMING:
                match next_:
                    case DefaultMeasureProfileStatus.READY:
                        return True
                return False
            case DefaultMeasureProfileStatus.READY:
                match next_:
                    case DefaultMeasureProfileStatus.DRAINING:
                        return True
                return False
            case DefaultMeasureProfileStatus.DRAINING:
                return next_ == DefaultMeasureProfileStatus.STOPPED
        return False

    def move_to(self, next_: DefaultMeasureProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default measure profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.sequence) + self.ratio, 2)

    def copy(self) -> DefaultMeasureProfile:
        return DefaultMeasureProfile(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            ratio=self.ratio,
            sequence=self.sequence,
            version=self.version,
            active=self.active,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_measure_profile(code: str, label: str) -> DefaultMeasureProfile:
    """Starts a default measure profile in status idle."""
    return DefaultMeasureProfile(
        code=code,
        label=label,
        reviewer="",
        external_ref="",
        ratio=0.0,
        sequence=0,
        version=0,
        active=False,
        attributes={},
        status=DefaultMeasureProfileStatus.IDLE,
    )


class DefaultMeasureProfileRule(Protocol):
    """A rule a default measure profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMeasureProfile) -> list[str]: ...


@dataclass
class DefaultMeasureProfileVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMeasureProfile) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultMeasureProfileRequiredCodeRule:
    message: str

    def check(self, item: DefaultMeasureProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMeasureProfileCodePrefixRule:
    prefix: str

    def check(self, item: DefaultMeasureProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultMeasureProfileExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultMeasureProfile) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMeasureProfileValidator:
    """Runs every rule of a default measure profile."""

    rules: list[DefaultMeasureProfileRule]

    def validate(self, item: DefaultMeasureProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultMeasureProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMeasureProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_measure_profile_validator() -> DefaultMeasureProfileValidator:
    return DefaultMeasureProfileValidator(
        rules=[DefaultMeasureProfileVersionRangeRule(min=255, max=86400), DefaultMeasureProfileRequiredCodeRule(message="default measure profile needs a value"), DefaultMeasureProfileCodePrefixRule(prefix="ACM"), DefaultMeasureProfileExternalRefLengthRule(max_length=16)],
    )


class DefaultMeasureProfileStore(Protocol):
    """Keeps default measure profiles by code."""

    def find(self, code: str) -> DefaultMeasureProfile | None: ...

    def save(self, item: DefaultMeasureProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMeasureProfile]: ...


@dataclass
class MemoryDefaultMeasureProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMeasureProfile]
    order: list[str]

    def find(self, code: str) -> DefaultMeasureProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMeasureProfile) -> None:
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

    def list(self) -> list[DefaultMeasureProfile]:
        out: list[DefaultMeasureProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_measure_profile_store() -> DefaultMeasureProfileStore:
    return MemoryDefaultMeasureProfileStore(items={}, order=[])


@dataclass
class CachedDefaultMeasureProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMeasureProfileStore
    entries: dict[str, DefaultMeasureProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMeasureProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMeasureProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMeasureProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMeasureProfile]:
        return self.inner.list()


def new_cached_default_measure_profile_store(
    inner: MemoryDefaultMeasureProfileStore,
    ttl: int,
    clock: Clock,
) -> DefaultMeasureProfileStore:
    return CachedDefaultMeasureProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMeasureProfileQuery:
    """Selects default measure profiles. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMeasureProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMeasureProfile]) -> list[DefaultMeasureProfile]:
        matched: list[DefaultMeasureProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_measure_profiles(
    store: DefaultMeasureProfileStore,
    query: DefaultMeasureProfileQuery,
) -> list[DefaultMeasureProfile]:
    return query.apply(store.list())


class DefaultMeasureProfileAdjuster(Protocol):
    """One step of the default measure profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMeasureProfile, value: float) -> float: ...


@dataclass
class RoundingDefaultMeasureProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultMeasureProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelDefaultMeasureProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultMeasureProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultMeasureProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultMeasureProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultMeasureProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultMeasureProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultMeasureProfileEngine:
    """Runs the default measure profile steps in order and keeps a trace of each."""

    steps: list[DefaultMeasureProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultMeasureProfile) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultMeasureProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_measure_profile_engine() -> DefaultMeasureProfileEngine:
    return DefaultMeasureProfileEngine(
        steps=[RoundingDefaultMeasureProfileAdjuster(step=0.05), LabelDefaultMeasureProfileAdjuster(factors={"west": 1.23}), CapDefaultMeasureProfileAdjuster(cap=45112.0), MinimumDefaultMeasureProfileAdjuster(minimum=10.2)],
        trace=[],
        floor=0.7,
        ceiling=5711.0,
    )


@dataclass
class DefaultMeasureProfileReport:
    """Totals of default measure profiles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_measure_profile_report(
    title: str,
    items: list[DefaultMeasureProfile],
    clock: Clock,
) -> DefaultMeasureProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultMeasureProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultMeasureProfileWorkflow:
    """Moves default measure profiles through their life cycle and keeps a journal of what it did."""

    store: DefaultMeasureProfileStore
    validator: DefaultMeasureProfileValidator
    clock: Clock
    journal: list[str]
    engine: DefaultMeasureProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default measure profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultMeasureProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default measure profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultMeasureProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default measure profile {code} not found")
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


def new_default_measure_profile_workflow(
    store: DefaultMeasureProfileStore,
    clock: Clock,
) -> DefaultMeasureProfileWorkflow:
    return DefaultMeasureProfileWorkflow(
        store=store,
        validator=default_default_measure_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_default_measure_profile_engine(),
    )


def merge_default_measure_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_measure_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53816.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53816.0:
            break
        spent += amount
        accepted += 1
    return accepted
