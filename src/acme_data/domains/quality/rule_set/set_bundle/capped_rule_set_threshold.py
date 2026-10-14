"""Capped rule set thresholds: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedRuleSetThresholdStatus(StrEnum):
    """Where a capped rule set threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedRuleSetThreshold:
    """One capped rule set threshold, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    owner_team: str
    currency: str
    channel: str
    visible: bool
    amount: float
    status: CappedRuleSetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetThresholdStatus) -> bool:
        match self.status:
            case CappedRuleSetThresholdStatus.PROPOSED:
                match next_:
                    case CappedRuleSetThresholdStatus.REJECTED:
                        return True
                return False
            case CappedRuleSetThresholdStatus.APPROVED:
                return next_ == CappedRuleSetThresholdStatus.REJECTED or next_ == CappedRuleSetThresholdStatus.WITHDRAWN
            case CappedRuleSetThresholdStatus.REJECTED:
                return next_ == CappedRuleSetThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedRuleSetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.sequence) + self.amount, 2)

    def copy(self) -> CappedRuleSetThreshold:
        return CappedRuleSetThreshold(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            owner_team=self.owner_team,
            currency=self.currency,
            channel=self.channel,
            visible=self.visible,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_rule_set_threshold(code: str, name: str) -> CappedRuleSetThreshold:
    """Starts a capped rule set threshold in status proposed."""
    return CappedRuleSetThreshold(
        code=code,
        name=name,
        sequence=0,
        owner_team="",
        currency="",
        channel="",
        visible=False,
        amount=0.0,
        status=CappedRuleSetThresholdStatus.PROPOSED,
    )


class CappedRuleSetThresholdRule(Protocol):
    """A rule a capped rule set threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedRuleSetThreshold) -> list[str]: ...


@dataclass
class CappedRuleSetThresholdVisibleGuardRule:
    limit: int

    def check(self, item: CappedRuleSetThreshold) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class CappedRuleSetThresholdSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CappedRuleSetThreshold) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class CappedRuleSetThresholdAmountRangeRule:
    min: float
    max: float

    def check(self, item: CappedRuleSetThreshold) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CappedRuleSetThresholdValidator:
    """Runs every rule of a capped rule set threshold."""

    rules: list[CappedRuleSetThresholdRule]

    def validate(self, item: CappedRuleSetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRuleSetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRuleSetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rule_set_threshold_validator() -> CappedRuleSetThresholdValidator:
    return CappedRuleSetThresholdValidator(
        rules=[CappedRuleSetThresholdVisibleGuardRule(limit=32), CappedRuleSetThresholdSequenceRangeRule(min=32, max=255), CappedRuleSetThresholdAmountRangeRule(min=8.7, max=1450.8)],
    )


class CappedRuleSetThresholdStore(Protocol):
    """Keeps capped rule set thresholds by code."""

    def find(self, code: str) -> CappedRuleSetThreshold | None: ...

    def save(self, item: CappedRuleSetThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRuleSetThreshold]: ...


@dataclass
class MemoryCappedRuleSetThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRuleSetThreshold]
    order: list[str]

    def find(self, code: str) -> CappedRuleSetThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRuleSetThreshold) -> None:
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

    def list(self) -> list[CappedRuleSetThreshold]:
        out: list[CappedRuleSetThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rule_set_threshold_store() -> CappedRuleSetThresholdStore:
    return MemoryCappedRuleSetThresholdStore(items={}, order=[])


@dataclass
class CachedCappedRuleSetThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRuleSetThresholdStore
    entries: dict[str, CappedRuleSetThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRuleSetThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRuleSetThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRuleSetThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRuleSetThreshold]:
        return self.inner.list()


def new_cached_capped_rule_set_threshold_store(
    inner: MemoryCappedRuleSetThresholdStore,
    ttl: int,
    clock: Clock,
) -> CappedRuleSetThresholdStore:
    return CachedCappedRuleSetThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRuleSetThresholdQuery:
    """Selects capped rule set thresholds. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRuleSetThreshold) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRuleSetThreshold]) -> list[CappedRuleSetThreshold]:
        matched: list[CappedRuleSetThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rule_set_thresholds(
    store: CappedRuleSetThresholdStore,
    query: CappedRuleSetThresholdQuery,
) -> list[CappedRuleSetThreshold]:
    return query.apply(store.list())


@dataclass
class CappedRuleSetThresholdReport:
    """Totals of capped rule set thresholds by owner team."""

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


def build_capped_rule_set_threshold_report(
    title: str,
    items: list[CappedRuleSetThreshold],
    clock: Clock,
) -> CappedRuleSetThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedRuleSetThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedRuleSetThresholdManager:
    """Moves capped rule set thresholds through their life cycle and keeps a journal of what it did."""

    store: CappedRuleSetThresholdStore
    validator: CappedRuleSetThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRuleSetThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRuleSetThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_capped_rule_set_threshold_manager(
    store: CappedRuleSetThresholdStore,
    clock: Clock,
) -> CappedRuleSetThresholdManager:
    return CappedRuleSetThresholdManager(
        store=store,
        validator=default_capped_rule_set_threshold_validator(),
        clock=clock,
        journal=[],
    )


def capped_rule_set_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def capped_rule_set_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95114.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95114.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_rule_set_threshold(score: float) -> str:
    """Names the band a capped rule set threshold score falls in."""
    if score < 4.5:
        return "medium"
    if score < 74.1:
        return "watch"
    if score < 90.7:
        return "low"
    if score < 98.9:
        return "ok"
    return "elevated"
