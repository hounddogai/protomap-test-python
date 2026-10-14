"""Capped consent groups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedConsentGroupStatus(StrEnum):
    """Where a capped consent group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedConsentGroup:
    """A capped consent group. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    notes: str
    minimum: float
    status: CappedConsentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConsentGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedConsentGroupStatus) -> bool:
        match self.status:
            case CappedConsentGroupStatus.REQUESTED:
                match next_:
                    case CappedConsentGroupStatus.GRANTED | CappedConsentGroupStatus.REVOKED:
                        return True
                return False
            case CappedConsentGroupStatus.GRANTED:
                match next_:
                    case CappedConsentGroupStatus.REVOKED | CappedConsentGroupStatus.EXPIRED:
                        return True
                return False
            case CappedConsentGroupStatus.REVOKED:
                match next_:
                    case CappedConsentGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedConsentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped consent group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> CappedConsentGroup:
        return CappedConsentGroup(
            code=self.code,
            title=self.title,
            source=self.source,
            notes=self.notes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_consent_group(code: str, title: str) -> CappedConsentGroup:
    """Starts a capped consent group in status requested."""
    return CappedConsentGroup(
        code=code,
        title=title,
        source="",
        notes="",
        minimum=0.0,
        status=CappedConsentGroupStatus.REQUESTED,
    )


class CappedConsentGroupRule(Protocol):
    """A rule a capped consent group must pass. Check returns its problems, or none."""

    def check(self, item: CappedConsentGroup) -> list[str]: ...


@dataclass
class CappedConsentGroupSourceLengthRule:
    max_length: int

    def check(self, item: CappedConsentGroup) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedConsentGroupRequiredSourceRule:
    message: str

    def check(self, item: CappedConsentGroup) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConsentGroupRequiredTitleRule:
    message: str

    def check(self, item: CappedConsentGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConsentGroupMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CappedConsentGroup) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedConsentGroupRequiredCodeRule:
    message: str

    def check(self, item: CappedConsentGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConsentGroupValidator:
    """Runs every rule of a capped consent group."""

    rules: list[CappedConsentGroupRule]

    def validate(self, item: CappedConsentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedConsentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConsentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_consent_group_validator() -> CappedConsentGroupValidator:
    return CappedConsentGroupValidator(
        rules=[CappedConsentGroupSourceLengthRule(max_length=16), CappedConsentGroupRequiredSourceRule(message="capped consent group needs an entry"), CappedConsentGroupRequiredTitleRule(message="capped consent group needs a value"), CappedConsentGroupMinimumRangeRule(min=7.9, max=4148.6), CappedConsentGroupRequiredCodeRule(message="capped consent group needs this field")],
    )


class CappedConsentGroupStore(Protocol):
    """Keeps capped consent groups by code."""

    def find(self, code: str) -> CappedConsentGroup | None: ...

    def save(self, item: CappedConsentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConsentGroup]: ...


@dataclass
class MemoryCappedConsentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConsentGroup]
    order: list[str]

    def find(self, code: str) -> CappedConsentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConsentGroup) -> None:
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

    def list(self) -> list[CappedConsentGroup]:
        out: list[CappedConsentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_consent_group_store() -> CappedConsentGroupStore:
    return MemoryCappedConsentGroupStore(items={}, order=[])


@dataclass
class CachedCappedConsentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConsentGroupStore
    entries: dict[str, CappedConsentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConsentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConsentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConsentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConsentGroup]:
        return self.inner.list()


def new_cached_capped_consent_group_store(
    inner: MemoryCappedConsentGroupStore,
    ttl: int,
    clock: Clock,
) -> CappedConsentGroupStore:
    return CachedCappedConsentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedConsentGroupQuery:
    """Selects capped consent groups. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConsentGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConsentGroup]) -> list[CappedConsentGroup]:
        matched: list[CappedConsentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_consent_groups(
    store: CappedConsentGroupStore,
    query: CappedConsentGroupQuery,
) -> list[CappedConsentGroup]:
    return query.apply(store.list())


class CappedConsentGroupStep(Protocol):
    """One step of the capped consent group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConsentGroup, value: float) -> float: ...


@dataclass
class CapCappedConsentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedConsentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceCappedConsentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CappedConsentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedConsentGroupMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: CappedConsentGroup, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CappedConsentGroupEngine:
    """Runs the capped consent group steps in order and keeps a trace of each."""

    steps: list[CappedConsentGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedConsentGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedConsentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_consent_group_engine() -> CappedConsentGroupEngine:
    return CappedConsentGroupEngine(
        steps=[CapCappedConsentGroupAdjuster(cap=15784.0), SourceCappedConsentGroupAdjuster(factors={"central": 0.81, "north": 1.01, "online": 0.8}), CappedConsentGroupMinimumOffsetAdjuster(weight=1.2)],
        trace=[],
        floor=0.3,
        ceiling=21283.3,
    )


@dataclass
class CappedConsentGroupView:
    """How screens and exports show a capped consent group."""

    code: str
    title: str
    source_text: str
    notes_text: str
    minimum_text: str
    status_label: str


def to_capped_consent_group_view(item: CappedConsentGroup) -> CappedConsentGroupView:
    return CappedConsentGroupView(
        code=truncate(item.code, 40),
        title=item.title,
        source_text=item.source,
        notes_text=truncate(item.notes, 40),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_consent_group_views(items: list[CappedConsentGroup]) -> list[CappedConsentGroupView]:
    views: list[CappedConsentGroupView] = []
    for item in items:
        views.append(to_capped_consent_group_view(item))
    return views


def sum_capped_consent_group_view(view: CappedConsentGroupView) -> float:
    parsed_minimum = float(view.minimum_text)
    return parsed_minimum


def probe_capped_consent_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-consent-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_consent_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_capped_consent_group_code(code: str) -> str:
    """Puts a capped consent group code in its canonical CCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCG-"):
        return clean
    return f"CCG-{clean.replace(' ', '-')}"


def capped_consent_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6577.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6577.0:
            break
        spent += amount
        accepted += 1
    return accepted
