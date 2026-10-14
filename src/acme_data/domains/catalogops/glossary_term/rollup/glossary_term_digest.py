"""Glossary term digests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlossaryTermDigestStatus(StrEnum):
    """Where a glossary term digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermDigest:
    """A glossary term digest. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    attributes: dict[str, str]
    expires_at: int
    starts_at: int
    maximum: float
    partition: str
    status: GlossaryTermDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermDigestStatus) -> bool:
        match self.status:
            case GlossaryTermDigestStatus.REQUESTED:
                return next_ == GlossaryTermDigestStatus.GRANTED
            case GlossaryTermDigestStatus.GRANTED:
                match next_:
                    case GlossaryTermDigestStatus.REVOKED | GlossaryTermDigestStatus.EXPIRED:
                        return True
                return False
            case GlossaryTermDigestStatus.REVOKED:
                return next_ == GlossaryTermDigestStatus.EXPIRED
        return False

    def move_to(self, next_: GlossaryTermDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.maximum + float(self.starts_at), 2)

    def copy(self) -> GlossaryTermDigest:
        return GlossaryTermDigest(
            code=self.code,
            name=self.name,
            column=self.column,
            attributes=self.attributes,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            maximum=self.maximum,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_digest(code: str, name: str) -> GlossaryTermDigest:
    """Starts a glossary term digest in status requested."""
    return GlossaryTermDigest(
        code=code,
        name=name,
        column="",
        attributes={},
        expires_at=0,
        starts_at=0,
        maximum=0.0,
        partition="",
        status=GlossaryTermDigestStatus.REQUESTED,
    )


class GlossaryTermDigestRule(Protocol):
    """A rule a glossary term digest must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermDigest) -> list[str]: ...


@dataclass
class GlossaryTermDigestRequiredNameRule:
    message: str

    def check(self, item: GlossaryTermDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermDigestNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermDigestRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermDigestColumnLengthRule:
    max_length: int

    def check(self, item: GlossaryTermDigest) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermDigestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermDigest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermDigestValidator:
    """Runs every rule of a glossary term digest."""

    rules: list[GlossaryTermDigestRule]

    def validate(self, item: GlossaryTermDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_digest_validator() -> GlossaryTermDigestValidator:
    return GlossaryTermDigestValidator(
        rules=[GlossaryTermDigestRequiredNameRule(message="glossary term digest needs an entry"), GlossaryTermDigestNameLengthRule(max_length=120), GlossaryTermDigestRequiredCodeRule(message="glossary term digest needs a value"), GlossaryTermDigestColumnLengthRule(max_length=80), GlossaryTermDigestExpiresAtRangeRule(min=64, max=86400)],
    )


class GlossaryTermDigestStore(Protocol):
    """Keeps glossary term digests by code."""

    def find(self, code: str) -> GlossaryTermDigest | None: ...

    def save(self, item: GlossaryTermDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermDigest]: ...


@dataclass
class MemoryGlossaryTermDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermDigest]
    order: list[str]

    def find(self, code: str) -> GlossaryTermDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermDigest) -> None:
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

    def list(self) -> list[GlossaryTermDigest]:
        out: list[GlossaryTermDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_digest_store() -> GlossaryTermDigestStore:
    return MemoryGlossaryTermDigestStore(items={}, order=[])


@dataclass
class CachedGlossaryTermDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermDigestStore
    entries: dict[str, GlossaryTermDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermDigest]:
        return self.inner.list()


def new_cached_glossary_term_digest_store(
    inner: MemoryGlossaryTermDigestStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermDigestStore:
    return CachedGlossaryTermDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermDigestQuery:
    """Selects glossary term digests. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermDigest]) -> list[GlossaryTermDigest]:
        matched: list[GlossaryTermDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_digests(
    store: GlossaryTermDigestStore,
    query: GlossaryTermDigestQuery,
) -> list[GlossaryTermDigest]:
    return query.apply(store.list())


class GlossaryTermDigestStep(Protocol):
    """One step of the glossary term digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermDigest, value: float) -> float: ...


@dataclass
class PercentGlossaryTermDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlossaryTermDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlossaryTermDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlossaryTermDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlossaryTermDigestEngine:
    """Runs the glossary term digest steps in order and keeps a trace of each."""

    steps: list[GlossaryTermDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermDigest) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_digest_engine() -> GlossaryTermDigestEngine:
    return GlossaryTermDigestEngine(
        steps=[PercentGlossaryTermDigestAdjuster(percent=-23.1), MinimumGlossaryTermDigestAdjuster(minimum=22.4), TieredGlossaryTermDigestAdjuster(bounds=[1269.0, 5409.0], rates=[1.03, 1.0]), RoundingGlossaryTermDigestAdjuster(step=0.25), CapGlossaryTermDigestAdjuster(cap=24736.0)],
        trace=[],
        floor=3.3,
        ceiling=61068.0,
    )


@dataclass
class GlossaryTermDigestView:
    """How screens and exports show a glossary term digest."""

    code: str
    name: str
    column: str
    expires_at: str
    starts_at: str
    maximum: str
    partition_text: str
    status_label: str


def to_glossary_term_digest_view(item: GlossaryTermDigest) -> GlossaryTermDigestView:
    return GlossaryTermDigestView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 40),
        column=item.column,
        expires_at=str(item.expires_at),
        starts_at=str(item.starts_at),
        maximum=format(item.maximum, ".2f"),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_digest_views(items: list[GlossaryTermDigest]) -> list[GlossaryTermDigestView]:
    views: list[GlossaryTermDigestView] = []
    for item in items:
        views.append(to_glossary_term_digest_view(item))
    return views


def sum_glossary_term_digest_view(view: GlossaryTermDigestView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_starts_at = int(view.starts_at)
    parsed_maximum = float(view.maximum)
    return float(parsed_expires_at) + float(parsed_starts_at) + parsed_maximum


def normalize_glossary_term_digest_code(code: str) -> str:
    """Puts a glossary term digest code in its canonical GTD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTD-"):
        return clean
    return f"GTD-{clean.replace(' ', '-')}"


def probe_glossary_term_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21485.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21485.0:
            break
        spent += amount
        accepted += 1
    return accepted
