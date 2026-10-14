"""Adaptive guardrail digests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveGuardrailDigestStatus(StrEnum):
    """Where a adaptive guardrail digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveGuardrailDigest:
    """A adaptive guardrail digest as the guardrail team keeps it."""

    code: str
    title: str
    owner_team: str
    ends_at: int
    description: str
    unit: str
    status: AdaptiveGuardrailDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGuardrailDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGuardrailDigestStatus) -> bool:
        match self.status:
            case AdaptiveGuardrailDigestStatus.OPEN:
                return next_ == AdaptiveGuardrailDigestStatus.ARCHIVED
            case AdaptiveGuardrailDigestStatus.IN_REVIEW:
                return next_ == AdaptiveGuardrailDigestStatus.REOPENED
            case AdaptiveGuardrailDigestStatus.RESOLVED:
                return next_ == AdaptiveGuardrailDigestStatus.REOPENED
            case AdaptiveGuardrailDigestStatus.REOPENED:
                match next_:
                    case AdaptiveGuardrailDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGuardrailDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive guardrail digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> AdaptiveGuardrailDigest:
        return AdaptiveGuardrailDigest(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            description=self.description,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_guardrail_digest(code: str, title: str) -> AdaptiveGuardrailDigest:
    """Starts a adaptive guardrail digest in status open."""
    return AdaptiveGuardrailDigest(
        code=code,
        title=title,
        owner_team="",
        ends_at=0,
        description="",
        unit="",
        status=AdaptiveGuardrailDigestStatus.OPEN,
    )


class AdaptiveGuardrailDigestRule(Protocol):
    """A rule a adaptive guardrail digest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGuardrailDigest) -> list[str]: ...


@dataclass
class AdaptiveGuardrailDigestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveGuardrailDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveGuardrailDigestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveGuardrailDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class AdaptiveGuardrailDigestTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveGuardrailDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGuardrailDigestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGuardrailDigest) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveGuardrailDigestValidator:
    """Runs every rule of a adaptive guardrail digest."""

    rules: list[AdaptiveGuardrailDigestRule]

    def validate(self, item: AdaptiveGuardrailDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveGuardrailDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGuardrailDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_guardrail_digest_validator() -> AdaptiveGuardrailDigestValidator:
    return AdaptiveGuardrailDigestValidator(
        rules=[AdaptiveGuardrailDigestCodePrefixRule(prefix="REF"), AdaptiveGuardrailDigestAllowedTitleRule(allowed=[]), AdaptiveGuardrailDigestTitleLengthRule(max_length=86400), AdaptiveGuardrailDigestEndsAtRangeRule(min=16, max=1000)],
    )


class AdaptiveGuardrailDigestStore(Protocol):
    """Keeps adaptive guardrail digests by code."""

    def find(self, code: str) -> AdaptiveGuardrailDigest | None: ...

    def save(self, item: AdaptiveGuardrailDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveGuardrailDigest]: ...


@dataclass
class MemoryAdaptiveGuardrailDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveGuardrailDigest]
    order: list[str]

    def find(self, code: str) -> AdaptiveGuardrailDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveGuardrailDigest) -> None:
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

    def list(self) -> list[AdaptiveGuardrailDigest]:
        out: list[AdaptiveGuardrailDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_guardrail_digest_store() -> AdaptiveGuardrailDigestStore:
    return MemoryAdaptiveGuardrailDigestStore(items={}, order=[])


@dataclass
class CachedAdaptiveGuardrailDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveGuardrailDigestStore
    entries: dict[str, AdaptiveGuardrailDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveGuardrailDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveGuardrailDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveGuardrailDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveGuardrailDigest]:
        return self.inner.list()


def new_cached_adaptive_guardrail_digest_store(
    inner: MemoryAdaptiveGuardrailDigestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveGuardrailDigestStore:
    return CachedAdaptiveGuardrailDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveGuardrailDigestQuery:
    """Selects adaptive guardrail digests. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveGuardrailDigest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveGuardrailDigest]) -> list[AdaptiveGuardrailDigest]:
        matched: list[AdaptiveGuardrailDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_guardrail_digests(
    store: AdaptiveGuardrailDigestStore,
    query: AdaptiveGuardrailDigestQuery,
) -> list[AdaptiveGuardrailDigest]:
    return query.apply(store.list())


class AdaptiveGuardrailDigestFactor(Protocol):
    """One step of the adaptive guardrail digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGuardrailDigest, value: float) -> float: ...


@dataclass
class OwnerTeamAdaptiveGuardrailDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveGuardrailDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveGuardrailDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveGuardrailDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveGuardrailDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveGuardrailDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveGuardrailDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveGuardrailDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveGuardrailDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveGuardrailDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveGuardrailDigestEngine:
    """Runs the adaptive guardrail digest steps in order and keeps a trace of each."""

    steps: list[AdaptiveGuardrailDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveGuardrailDigest) -> float:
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

    def evaluate_all(self, items: list[AdaptiveGuardrailDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_guardrail_digest_engine() -> AdaptiveGuardrailDigestEngine:
    return AdaptiveGuardrailDigestEngine(
        steps=[OwnerTeamAdaptiveGuardrailDigestAdjuster(factors={"retail": 0.97}), PercentAdaptiveGuardrailDigestAdjuster(percent=-16.8), RoundingAdaptiveGuardrailDigestAdjuster(step=5.0), CapAdaptiveGuardrailDigestAdjuster(cap=1971.0), TieredAdaptiveGuardrailDigestAdjuster(bounds=[7501.0, 7714.0], rates=[1.11, 1.13])],
        trace=[],
        floor=5.0,
        ceiling=74607.6,
    )


@dataclass
class AdaptiveGuardrailDigestView:
    """How screens and exports show a adaptive guardrail digest."""

    code: str
    title: str
    owner_team_text: str
    ends_at_text: str
    description_text: str
    unit: str
    status_label: str


def to_adaptive_guardrail_digest_view(item: AdaptiveGuardrailDigest) -> AdaptiveGuardrailDigestView:
    return AdaptiveGuardrailDigestView(
        code=truncate(item.code, 64),
        title=item.title,
        owner_team_text=truncate(item.owner_team, 64),
        ends_at_text=str(item.ends_at),
        description_text=item.description,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_guardrail_digest_views(items: list[AdaptiveGuardrailDigest]) -> list[AdaptiveGuardrailDigestView]:
    views: list[AdaptiveGuardrailDigestView] = []
    for item in items:
        views.append(to_adaptive_guardrail_digest_view(item))
    return views


def sum_adaptive_guardrail_digest_view(view: AdaptiveGuardrailDigestView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_ends_at)


@dataclass
class AdaptiveGuardrailDigestReport:
    """Totals of adaptive guardrail digests by owner team."""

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


def build_adaptive_guardrail_digest_report(
    title: str,
    items: list[AdaptiveGuardrailDigest],
    clock: Clock,
) -> AdaptiveGuardrailDigestReport:
    groups: dict[str, list[AdaptiveGuardrailDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveGuardrailDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveGuardrailDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveGuardrailDigestService:
    """Moves adaptive guardrail digests through their life cycle and keeps a journal of what it did."""

    store: AdaptiveGuardrailDigestStore
    validator: AdaptiveGuardrailDigestValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveGuardrailDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveGuardrailDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveGuardrailDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail digest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_guardrail_digest_service(
    store: AdaptiveGuardrailDigestStore,
    clock: Clock,
) -> AdaptiveGuardrailDigestService:
    return AdaptiveGuardrailDigestService(
        store=store,
        validator=default_adaptive_guardrail_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_guardrail_digest_engine(),
    )


def classify_adaptive_guardrail_digest(score: float) -> str:
    """Names the band a adaptive guardrail digest score falls in."""
    if score < 65.5:
        return "critical"
    if score < 75.5:
        return "medium"
    if score < 82.9:
        return "high"
    if score < 96.2:
        return "low"
    return "ok"


def normalize_adaptive_guardrail_digest_code(code: str) -> str:
    """Puts a adaptive guardrail digest code in its canonical AGD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGD-"):
        return clean
    return f"AGD-{clean.replace(' ', '-')}"


def adaptive_guardrail_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
