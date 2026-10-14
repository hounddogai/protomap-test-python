"""Capped rule set summaries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedRuleSetSummaryStatus(StrEnum):
    """Where a capped rule set summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedRuleSetSummary:
    """One capped rule set summary, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    expires_at: int
    active: bool
    dataset_id: str
    ends_at: int
    external_ref: str
    status: CappedRuleSetSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetSummaryStatus) -> bool:
        match self.status:
            case CappedRuleSetSummaryStatus.REQUESTED:
                match next_:
                    case CappedRuleSetSummaryStatus.GRANTED | CappedRuleSetSummaryStatus.EXPIRED:
                        return True
                return False
            case CappedRuleSetSummaryStatus.GRANTED:
                match next_:
                    case CappedRuleSetSummaryStatus.REVOKED | CappedRuleSetSummaryStatus.EXPIRED:
                        return True
                return False
            case CappedRuleSetSummaryStatus.REVOKED:
                return next_ == CappedRuleSetSummaryStatus.EXPIRED
        return False

    def move_to(self, next_: CappedRuleSetSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'capped rule set summary'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.expires_at) - float(self.ends_at), 2)

    def copy(self) -> CappedRuleSetSummary:
        return CappedRuleSetSummary(
            code=self.code,
            name=self.name,
            partition=self.partition,
            expires_at=self.expires_at,
            active=self.active,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rule_set_summary(code: str, name: str) -> CappedRuleSetSummary:
    """Starts a capped rule set summary in status requested."""
    return CappedRuleSetSummary(
        code=code,
        name=name,
        partition="",
        expires_at=0,
        active=False,
        dataset_id="",
        ends_at=0,
        external_ref="",
        status=CappedRuleSetSummaryStatus.REQUESTED,
    )


class CappedRuleSetSummaryRule(Protocol):
    """A rule a capped rule set summary must pass. Check returns its problems, or none."""

    def check(self, item: CappedRuleSetSummary) -> list[str]: ...


@dataclass
class CappedRuleSetSummaryRequiredCodeRule:
    message: str

    def check(self, item: CappedRuleSetSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRuleSetSummaryPartitionLengthRule:
    max_length: int

    def check(self, item: CappedRuleSetSummary) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRuleSetSummaryAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: CappedRuleSetSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is duplicated"]
        return []


@dataclass
class CappedRuleSetSummaryValidator:
    """Runs every rule of a capped rule set summary."""

    rules: list[CappedRuleSetSummaryRule]

    def validate(self, item: CappedRuleSetSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedRuleSetSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRuleSetSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rule_set_summary_validator() -> CappedRuleSetSummaryValidator:
    return CappedRuleSetSummaryValidator(
        rules=[CappedRuleSetSummaryRequiredCodeRule(message="capped rule set summary needs a value"), CappedRuleSetSummaryPartitionLengthRule(max_length=80), CappedRuleSetSummaryAllowedExternalRefRule(allowed=[])],
    )


class CappedRuleSetSummaryStore(Protocol):
    """Keeps capped rule set summaries by code."""

    def find(self, code: str) -> CappedRuleSetSummary | None: ...

    def save(self, item: CappedRuleSetSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRuleSetSummary]: ...


@dataclass
class MemoryCappedRuleSetSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRuleSetSummary]
    order: list[str]

    def find(self, code: str) -> CappedRuleSetSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRuleSetSummary) -> None:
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

    def list(self) -> list[CappedRuleSetSummary]:
        out: list[CappedRuleSetSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rule_set_summary_store() -> CappedRuleSetSummaryStore:
    return MemoryCappedRuleSetSummaryStore(items={}, order=[])


@dataclass
class CachedCappedRuleSetSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRuleSetSummaryStore
    entries: dict[str, CappedRuleSetSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRuleSetSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRuleSetSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRuleSetSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRuleSetSummary]:
        return self.inner.list()


def new_cached_capped_rule_set_summary_store(
    inner: MemoryCappedRuleSetSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedRuleSetSummaryStore:
    return CachedCappedRuleSetSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRuleSetSummaryQuery:
    """Selects capped rule set summaries. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRuleSetSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRuleSetSummary]) -> list[CappedRuleSetSummary]:
        matched: list[CappedRuleSetSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rule_set_summaries(
    store: CappedRuleSetSummaryStore,
    query: CappedRuleSetSummaryQuery,
) -> list[CappedRuleSetSummary]:
    return query.apply(store.list())


class CappedRuleSetSummaryAdjuster(Protocol):
    """One step of the capped rule set summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRuleSetSummary, value: float) -> float: ...


@dataclass
class FlaggedCappedRuleSetSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedRuleSetSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedRuleSetSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedRuleSetSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedRuleSetSummaryEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: CappedRuleSetSummary, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentCappedRuleSetSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedRuleSetSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedRuleSetSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedRuleSetSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedRuleSetSummaryEngine:
    """Runs the capped rule set summary steps in order and keeps a trace of each."""

    steps: list[CappedRuleSetSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedRuleSetSummary) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[CappedRuleSetSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_rule_set_summary_engine(flags: Registry) -> CappedRuleSetSummaryEngine:
    return CappedRuleSetSummaryEngine(
        steps=[FlaggedCappedRuleSetSummaryAdjuster(flags=flags, flag="capped-rule-set-summary-seasonal", percent=-5.8), MinimumCappedRuleSetSummaryAdjuster(minimum=41.8), CappedRuleSetSummaryEndsAtOffsetAdjuster(weight=1.83), PercentCappedRuleSetSummaryAdjuster(percent=6.5), TieredCappedRuleSetSummaryAdjuster(bounds=[4813.0, 5314.0, 8307.0, 8886.0], rates=[0.85, 0.94, 0.97, 1.1])],
        trace=[],
        floor=2.9,
        ceiling=26268.1,
    )


@dataclass
class CappedRuleSetSummaryCoordinator:
    """Moves capped rule set summaries through their life cycle and keeps a journal of what it did."""

    store: CappedRuleSetSummaryStore
    validator: CappedRuleSetSummaryValidator
    clock: Clock
    journal: list[str]
    engine: CappedRuleSetSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRuleSetSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRuleSetSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_rule_set_summary_coordinator(
    store: CappedRuleSetSummaryStore,
    clock: Clock,
    flags: Registry,
) -> CappedRuleSetSummaryCoordinator:
    return CappedRuleSetSummaryCoordinator(
        store=store,
        validator=default_capped_rule_set_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_rule_set_summary_engine(flags),
    )


def capped_rule_set_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def capped_rule_set_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def capped_rule_set_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_rule_set_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87737.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87737.0:
            break
        spent += amount
        accepted += 1
    return accepted
