"""Chargeback drafts: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackDraftStatus(StrEnum):
    """Where a chargeback draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ChargebackDraft:
    """A chargeback draft. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    currency: str
    checksum: str
    budget: float
    timezone: str
    summary: str
    status: ChargebackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ChargebackDraftStatus) -> bool:
        match self.status:
            case ChargebackDraftStatus.DRAFT:
                return next_ == ChargebackDraftStatus.PENDING
            case ChargebackDraftStatus.PENDING:
                return next_ == ChargebackDraftStatus.ACTIVE or next_ == ChargebackDraftStatus.SUSPENDED
            case ChargebackDraftStatus.ACTIVE:
                match next_:
                    case ChargebackDraftStatus.SUSPENDED:
                        return True
                return False
            case ChargebackDraftStatus.SUSPENDED:
                return next_ == ChargebackDraftStatus.CLOSED
        return False

    def move_to(self, next_: ChargebackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> ChargebackDraft:
        return ChargebackDraft(
            code=self.code,
            label=self.label,
            active=self.active,
            currency=self.currency,
            checksum=self.checksum,
            budget=self.budget,
            timezone=self.timezone,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_draft(code: str, label: str) -> ChargebackDraft:
    """Starts a chargeback draft in status draft."""
    return ChargebackDraft(
        code=code,
        label=label,
        active=False,
        currency="",
        checksum="",
        budget=0.0,
        timezone="",
        summary="",
        status=ChargebackDraftStatus.DRAFT,
    )


class ChargebackDraftRule(Protocol):
    """A rule a chargeback draft must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackDraft) -> list[str]: ...


@dataclass
class ChargebackDraftCurrencyLengthRule:
    max_length: int

    def check(self, item: ChargebackDraft) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackDraftAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ChargebackDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is unknown"]
        return []


@dataclass
class ChargebackDraftRequiredChecksumRule:
    message: str

    def check(self, item: ChargebackDraft) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackDraftValidator:
    """Runs every rule of a chargeback draft."""

    rules: list[ChargebackDraftRule]

    def validate(self, item: ChargebackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_draft_validator() -> ChargebackDraftValidator:
    return ChargebackDraftValidator(
        rules=[ChargebackDraftCurrencyLengthRule(max_length=80), ChargebackDraftAllowedChecksumRule(allowed=["seasonal", "batched", "scheduled"]), ChargebackDraftRequiredChecksumRule(message="chargeback draft needs an entry")],
    )


class ChargebackDraftStore(Protocol):
    """Keeps chargeback drafts by code."""

    def find(self, code: str) -> ChargebackDraft | None: ...

    def save(self, item: ChargebackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackDraft]: ...


@dataclass
class MemoryChargebackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackDraft]
    order: list[str]

    def find(self, code: str) -> ChargebackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackDraft) -> None:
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

    def list(self) -> list[ChargebackDraft]:
        out: list[ChargebackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_draft_store() -> ChargebackDraftStore:
    return MemoryChargebackDraftStore(items={}, order=[])


@dataclass
class CachedChargebackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackDraftStore
    entries: dict[str, ChargebackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackDraft]:
        return self.inner.list()


def new_cached_chargeback_draft_store(
    inner: MemoryChargebackDraftStore,
    ttl: int,
    clock: Clock,
) -> ChargebackDraftStore:
    return CachedChargebackDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackDraftQuery:
    """Selects chargeback drafts. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackDraft]) -> list[ChargebackDraft]:
        matched: list[ChargebackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_drafts(store: ChargebackDraftStore, query: ChargebackDraftQuery) -> list[ChargebackDraft]:
    return query.apply(store.list())


class ChargebackDraftAdjuster(Protocol):
    """One step of the chargeback draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackDraft, value: float) -> float: ...


@dataclass
class ChargebackDraftBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ChargebackDraft, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumChargebackDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingChargebackDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapChargebackDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelChargebackDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredChargebackDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackDraftEngine:
    """Runs the chargeback draft steps in order and keeps a trace of each."""

    steps: list[ChargebackDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_draft_engine() -> ChargebackDraftEngine:
    return ChargebackDraftEngine(
        steps=[ChargebackDraftBudgetOffsetAdjuster(weight=0.33), MinimumChargebackDraftAdjuster(minimum=36.2), RoundingChargebackDraftAdjuster(step=0.5), CapChargebackDraftAdjuster(cap=7326.0), LabelChargebackDraftAdjuster(factors={"online": 1.38, "west": 0.88}), TieredChargebackDraftAdjuster(bounds=[877.0, 2470.0, 6018.0, 8253.0], rates=[0.84, 0.83, 1.04, 0.94])],
        trace=[],
        floor=3.3,
        ceiling=68886.7,
    )


@dataclass
class ChargebackDraftReport:
    """Totals of chargeback drafts by label."""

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


def build_chargeback_draft_report(title: str, items: list[ChargebackDraft], clock: Clock) -> ChargebackDraftReport:
    groups: dict[str, list[ChargebackDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ChargebackDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackDraftManager:
    """Moves chargeback drafts through their life cycle and keeps a journal of what it did."""

    store: ChargebackDraftStore
    validator: ChargebackDraftValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_chargeback_draft_manager(store: ChargebackDraftStore, clock: Clock) -> ChargebackDraftManager:
    return ChargebackDraftManager(
        store=store,
        validator=default_chargeback_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_draft_engine(),
    )


def classify_chargeback_draft(score: float) -> str:
    """Names the band a chargeback draft score falls in."""
    if score < 33.8:
        return "low"
    if score < 48.4:
        return "high"
    if score < 71.1:
        return "watch"
    return "critical"


def chargeback_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_chargeback_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_chargeback_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
