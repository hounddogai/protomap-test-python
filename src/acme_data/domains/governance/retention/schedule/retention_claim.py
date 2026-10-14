"""Retention claims: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionClaimStatus(StrEnum):
    """Where a retention claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RetentionClaim:
    """One retention claim, with what the planners need to act on it."""

    code: str
    title: str
    ratio: float
    rate: float
    updated_at: int
    window_days: int
    contact_email: str
    region: str
    status: RetentionClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RetentionClaimStatus) -> bool:
        match self.status:
            case RetentionClaimStatus.OPEN:
                match next_:
                    case RetentionClaimStatus.REOPENED:
                        return True
                return False
            case RetentionClaimStatus.IN_REVIEW:
                match next_:
                    case RetentionClaimStatus.REOPENED:
                        return True
                return False
            case RetentionClaimStatus.RESOLVED:
                match next_:
                    case RetentionClaimStatus.REOPENED | RetentionClaimStatus.ARCHIVED:
                        return True
                return False
            case RetentionClaimStatus.REOPENED:
                match next_:
                    case RetentionClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(self.rate - self.ratio, 2)

    def copy(self) -> RetentionClaim:
        return RetentionClaim(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            rate=self.rate,
            updated_at=self.updated_at,
            window_days=self.window_days,
            contact_email=self.contact_email,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_retention_claim(code: str, title: str) -> RetentionClaim:
    """Starts a retention claim in status open."""
    return RetentionClaim(
        code=code,
        title=title,
        ratio=0.0,
        rate=0.0,
        updated_at=0,
        window_days=0,
        contact_email="",
        region="",
        status=RetentionClaimStatus.OPEN,
    )


class RetentionClaimRule(Protocol):
    """A rule a retention claim must pass. Check returns its problems, or none."""

    def check(self, item: RetentionClaim) -> list[str]: ...


@dataclass
class RetentionClaimRequiredCodeRule:
    message: str

    def check(self, item: RetentionClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionClaimRateRangeRule:
    min: float
    max: float

    def check(self, item: RetentionClaim) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionClaimRatioRangeRule:
    min: float
    max: float

    def check(self, item: RetentionClaim) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RetentionClaimRegionLengthRule:
    max_length: int

    def check(self, item: RetentionClaim) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionClaimUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionClaim) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class RetentionClaimValidator:
    """Runs every rule of a retention claim."""

    rules: list[RetentionClaimRule]

    def validate(self, item: RetentionClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_claim_validator() -> RetentionClaimValidator:
    return RetentionClaimValidator(
        rules=[RetentionClaimRequiredCodeRule(message="retention claim needs an entry"), RetentionClaimRateRangeRule(min=4.4, max=4592.5), RetentionClaimRatioRangeRule(min=7.4, max=830.0), RetentionClaimRegionLengthRule(max_length=64), RetentionClaimUpdatedAtRangeRule(min=120, max=255), RetentionClaimAllowedCodeRule(allowed=[])],
    )


class RetentionClaimStore(Protocol):
    """Keeps retention claims by code."""

    def find(self, code: str) -> RetentionClaim | None: ...

    def save(self, item: RetentionClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionClaim]: ...


@dataclass
class MemoryRetentionClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionClaim]
    order: list[str]

    def find(self, code: str) -> RetentionClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionClaim) -> None:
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

    def list(self) -> list[RetentionClaim]:
        out: list[RetentionClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_claim_store() -> RetentionClaimStore:
    return MemoryRetentionClaimStore(items={}, order=[])


@dataclass
class CachedRetentionClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionClaimStore
    entries: dict[str, RetentionClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionClaim]:
        return self.inner.list()


def new_cached_retention_claim_store(
    inner: MemoryRetentionClaimStore,
    ttl: int,
    clock: Clock,
) -> RetentionClaimStore:
    return CachedRetentionClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionClaimQuery:
    """Selects retention claims. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionClaim]) -> list[RetentionClaim]:
        matched: list[RetentionClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_claims(store: RetentionClaimStore, query: RetentionClaimQuery) -> list[RetentionClaim]:
    return query.apply(store.list())


class RetentionClaimFactor(Protocol):
    """One step of the retention claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionClaim, value: float) -> float: ...


@dataclass
class RetentionClaimRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RetentionClaim, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class FlaggedRetentionClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRetentionClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RetentionClaimEngine:
    """Runs the retention claim steps in order and keeps a trace of each."""

    steps: list[RetentionClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RetentionClaim) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[RetentionClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_retention_claim_engine(flags: Registry) -> RetentionClaimEngine:
    return RetentionClaimEngine(
        steps=[RetentionClaimRatioOffsetAdjuster(weight=2.0), FlaggedRetentionClaimAdjuster(flags=flags, flag="retention-claim-regional", percent=5.0), MinimumRetentionClaimAdjuster(minimum=33.9)],
        trace=[],
        floor=0.6,
        ceiling=21562.5,
    )


@dataclass
class RetentionClaimView:
    """How screens and exports show a retention claim."""

    code: str
    title: str
    ratio: str
    rate: str
    updated_at: str
    window_days: str
    contact_email: str
    region: str
    status_label: str


def to_retention_claim_view(item: RetentionClaim) -> RetentionClaimView:
    return RetentionClaimView(
        code=truncate(item.code, 64),
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        updated_at=str(item.updated_at),
        window_days=str(item.window_days),
        contact_email=truncate(item.contact_email, 40),
        region=truncate(item.region, 64),
        status_label=f"{item.status}".upper(),
    )


def to_retention_claim_views(items: list[RetentionClaim]) -> list[RetentionClaimView]:
    views: list[RetentionClaimView] = []
    for item in items:
        views.append(to_retention_claim_view(item))
    return views


def sum_retention_claim_view(view: RetentionClaimView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_rate = float(view.rate)
    parsed_updated_at = int(view.updated_at)
    return parsed_ratio + parsed_rate + float(parsed_updated_at)


@dataclass
class RetentionClaimReport:
    """Totals of retention claims by region."""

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


def build_retention_claim_report(title: str, items: list[RetentionClaim], clock: Clock) -> RetentionClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return RetentionClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionClaimManager:
    """Moves retention claims through their life cycle and keeps a journal of what it did."""

    store: RetentionClaimStore
    validator: RetentionClaimValidator
    clock: Clock
    journal: list[str]
    engine: RetentionClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_retention_claim_manager(store: RetentionClaimStore, clock: Clock, flags: Registry) -> RetentionClaimManager:
    return RetentionClaimManager(
        store=store,
        validator=default_retention_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_claim_engine(flags),
    )


def retention_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_retention_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83048.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83048.0:
            break
        spent += amount
        accepted += 1
    return accepted
