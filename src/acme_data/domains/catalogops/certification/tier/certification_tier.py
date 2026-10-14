"""Certification tiers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationTierStatus(StrEnum):
    """Where a certification tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CertificationTier:
    """The record of a certification tier and its current status."""

    code: str
    name: str
    owner_team: str
    sample_rate: float
    active: bool
    duration_minutes: int
    title: str
    pinned: bool
    status: CertificationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CertificationTierStatus) -> bool:
        match self.status:
            case CertificationTierStatus.PROPOSED:
                return next_ == CertificationTierStatus.APPROVED or next_ == CertificationTierStatus.WITHDRAWN
            case CertificationTierStatus.APPROVED:
                match next_:
                    case CertificationTierStatus.WITHDRAWN:
                        return True
                return False
            case CertificationTierStatus.REJECTED:
                return next_ == CertificationTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: CertificationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(self.sample_rate * float(self.duration_minutes), 2)

    def copy(self) -> CertificationTier:
        return CertificationTier(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            sample_rate=self.sample_rate,
            active=self.active,
            duration_minutes=self.duration_minutes,
            title=self.title,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_certification_tier(code: str, name: str) -> CertificationTier:
    """Starts a certification tier in status proposed."""
    return CertificationTier(
        code=code,
        name=name,
        owner_team="",
        sample_rate=0.0,
        active=False,
        duration_minutes=0,
        title="",
        pinned=False,
        status=CertificationTierStatus.PROPOSED,
    )


class CertificationTierRule(Protocol):
    """A rule a certification tier must pass. Check returns its problems, or none."""

    def check(self, item: CertificationTier) -> list[str]: ...


@dataclass
class CertificationTierCodePrefixRule:
    prefix: str

    def check(self, item: CertificationTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationTierRequiredTitleRule:
    message: str

    def check(self, item: CertificationTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationTierCodeLengthRule:
    max_length: int

    def check(self, item: CertificationTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationTierActiveGuardRule:
    limit: float

    def check(self, item: CertificationTier) -> list[str]:
        if item.active and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while active"]
        return []


@dataclass
class CertificationTierAllowedNameRule:
    allowed: list[str]

    def check(self, item: CertificationTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class CertificationTierValidator:
    """Runs every rule of a certification tier."""

    rules: list[CertificationTierRule]

    def validate(self, item: CertificationTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_tier_validator() -> CertificationTierValidator:
    return CertificationTierValidator(
        rules=[CertificationTierCodePrefixRule(prefix="Q"), CertificationTierRequiredTitleRule(message="certification tier needs this field"), CertificationTierCodeLengthRule(max_length=120), CertificationTierActiveGuardRule(limit=1.4), CertificationTierAllowedNameRule(allowed=["strict"])],
    )


class CertificationTierStore(Protocol):
    """Keeps certification tiers by code."""

    def find(self, code: str) -> CertificationTier | None: ...

    def save(self, item: CertificationTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationTier]: ...


@dataclass
class MemoryCertificationTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationTier]
    order: list[str]

    def find(self, code: str) -> CertificationTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationTier) -> None:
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

    def list(self) -> list[CertificationTier]:
        out: list[CertificationTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_tier_store() -> CertificationTierStore:
    return MemoryCertificationTierStore(items={}, order=[])


@dataclass
class CachedCertificationTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationTierStore
    entries: dict[str, CertificationTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationTier]:
        return self.inner.list()


def new_cached_certification_tier_store(
    inner: MemoryCertificationTierStore,
    ttl: int,
    clock: Clock,
) -> CertificationTierStore:
    return CachedCertificationTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CertificationTierQuery:
    """Selects certification tiers. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationTier) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationTier]) -> list[CertificationTier]:
        matched: list[CertificationTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_tiers(
    store: CertificationTierStore,
    query: CertificationTierQuery,
) -> list[CertificationTier]:
    return query.apply(store.list())


class CertificationTierAdjuster(Protocol):
    """One step of the certification tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationTier, value: float) -> float: ...


@dataclass
class TieredCertificationTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCertificationTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationTierSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: CertificationTier, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedCertificationTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCertificationTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamCertificationTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CertificationTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationTierEngine:
    """Runs the certification tier steps in order and keeps a trace of each."""

    steps: list[CertificationTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationTier) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CertificationTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_tier_engine(flags: Registry) -> CertificationTierEngine:
    return CertificationTierEngine(
        steps=[TieredCertificationTierAdjuster(bounds=[2702.0, 3405.0], rates=[1.07, 1.03]), RoundingCertificationTierAdjuster(step=5.0), CertificationTierSampleRateOffsetAdjuster(weight=0.77), FlaggedCertificationTierAdjuster(flags=flags, flag="certification-tier-rolling", percent=-5.1), MinimumCertificationTierAdjuster(minimum=7.0), OwnerTeamCertificationTierAdjuster(factors={"south": 1.01})],
        trace=[],
        floor=2.2,
        ceiling=91593.3,
    )


@dataclass
class CertificationTierReport:
    """Totals of certification tiers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_certification_tier_report(
    title: str,
    items: list[CertificationTier],
    clock: Clock,
) -> CertificationTierReport:
    groups: dict[str, list[CertificationTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return CertificationTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationTierService:
    """Moves certification tiers through their life cycle and keeps a journal of what it did."""

    store: CertificationTierStore
    validator: CertificationTierValidator
    clock: Clock
    journal: list[str]
    engine: CertificationTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_certification_tier_service(
    store: CertificationTierStore,
    clock: Clock,
    flags: Registry,
) -> CertificationTierService:
    return CertificationTierService(
        store=store,
        validator=default_certification_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_tier_engine(flags),
    )


def certification_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def certification_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45568.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45568.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_certification_tier(score: float) -> str:
    """Names the band a certification tier score falls in."""
    if score < 17.3:
        return "elevated"
    if score < 35.4:
        return "high"
    if score < 56.4:
        return "medium"
    return "watch"
