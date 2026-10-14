"""Primary certification digests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCertificationDigestStatus(StrEnum):
    """Where a primary certification digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryCertificationDigest:
    """One primary certification digest, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    weight: float
    region: str
    status: PrimaryCertificationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationDigestStatus) -> bool:
        match self.status:
            case PrimaryCertificationDigestStatus.REQUESTED:
                match next_:
                    case PrimaryCertificationDigestStatus.GRANTED:
                        return True
                return False
            case PrimaryCertificationDigestStatus.GRANTED:
                match next_:
                    case PrimaryCertificationDigestStatus.EXPIRED:
                        return True
                return False
            case PrimaryCertificationDigestStatus.REVOKED:
                match next_:
                    case PrimaryCertificationDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCertificationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary certification digest'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.ceiling + self.weight, 2)

    def copy(self) -> PrimaryCertificationDigest:
        return PrimaryCertificationDigest(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            weight=self.weight,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_certification_digest(code: str, label: str) -> PrimaryCertificationDigest:
    """Starts a primary certification digest in status requested."""
    return PrimaryCertificationDigest(
        code=code,
        label=label,
        ceiling=0.0,
        weight=0.0,
        region="",
        status=PrimaryCertificationDigestStatus.REQUESTED,
    )


class PrimaryCertificationDigestRule(Protocol):
    """A rule a primary certification digest must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationDigest) -> list[str]: ...


@dataclass
class PrimaryCertificationDigestRequiredLabelRule:
    message: str

    def check(self, item: PrimaryCertificationDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationDigestCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCertificationDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCertificationDigestWeightRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCertificationDigest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCertificationDigestRequiredRegionRule:
    message: str

    def check(self, item: PrimaryCertificationDigest) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationDigestValidator:
    """Runs every rule of a primary certification digest."""

    rules: list[PrimaryCertificationDigestRule]

    def validate(self, item: PrimaryCertificationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_digest_validator() -> PrimaryCertificationDigestValidator:
    return PrimaryCertificationDigestValidator(
        rules=[PrimaryCertificationDigestRequiredLabelRule(message="primary certification digest needs an entry"), PrimaryCertificationDigestCodePrefixRule(prefix="Q"), PrimaryCertificationDigestWeightRangeRule(min=5.0, max=2552.5), PrimaryCertificationDigestRequiredRegionRule(message="primary certification digest needs a value")],
    )


class PrimaryCertificationDigestStore(Protocol):
    """Keeps primary certification digests by code."""

    def find(self, code: str) -> PrimaryCertificationDigest | None: ...

    def save(self, item: PrimaryCertificationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCertificationDigest]: ...


@dataclass
class MemoryPrimaryCertificationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCertificationDigest]
    order: list[str]

    def find(self, code: str) -> PrimaryCertificationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCertificationDigest) -> None:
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

    def list(self) -> list[PrimaryCertificationDigest]:
        out: list[PrimaryCertificationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_certification_digest_store() -> PrimaryCertificationDigestStore:
    return MemoryPrimaryCertificationDigestStore(items={}, order=[])


@dataclass
class CachedPrimaryCertificationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCertificationDigestStore
    entries: dict[str, PrimaryCertificationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCertificationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCertificationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCertificationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCertificationDigest]:
        return self.inner.list()


def new_cached_primary_certification_digest_store(
    inner: MemoryPrimaryCertificationDigestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCertificationDigestStore:
    return CachedPrimaryCertificationDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCertificationDigestQuery:
    """Selects primary certification digests. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCertificationDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCertificationDigest]) -> list[PrimaryCertificationDigest]:
        matched: list[PrimaryCertificationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_certification_digests(
    store: PrimaryCertificationDigestStore,
    query: PrimaryCertificationDigestQuery,
) -> list[PrimaryCertificationDigest]:
    return query.apply(store.list())


class PrimaryCertificationDigestModifier(Protocol):
    """One step of the primary certification digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationDigest, value: float) -> float: ...


@dataclass
class PrimaryCertificationDigestWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: PrimaryCertificationDigest, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentPrimaryCertificationDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCertificationDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryCertificationDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCertificationDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCertificationDigestEngine:
    """Runs the primary certification digest steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryCertificationDigest) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PrimaryCertificationDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_certification_digest_engine() -> PrimaryCertificationDigestEngine:
    return PrimaryCertificationDigestEngine(
        steps=[PrimaryCertificationDigestWeightOffsetAdjuster(weight=0.26), PercentPrimaryCertificationDigestAdjuster(percent=-20.0), CapPrimaryCertificationDigestAdjuster(cap=43000.0)],
        trace=[],
        floor=0.4,
        ceiling=70305.8,
    )


@dataclass
class PrimaryCertificationDigestReport:
    """Totals of primary certification digests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_primary_certification_digest_report(
    title: str,
    items: list[PrimaryCertificationDigest],
    clock: Clock,
) -> PrimaryCertificationDigestReport:
    groups: dict[str, list[PrimaryCertificationDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryCertificationDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return PrimaryCertificationDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_certification_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40822.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40822.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_certification_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_certification_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
