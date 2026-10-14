"""Pending notebook slots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingNotebookSlotStatus(StrEnum):
    """Where a pending notebook slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingNotebookSlot:
    """A pending notebook slot. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    currency: str
    attributes: dict[str, str]
    external_ref: str
    duration_minutes: int
    score: float
    country: str
    status: PendingNotebookSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingNotebookSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingNotebookSlotStatus) -> bool:
        match self.status:
            case PendingNotebookSlotStatus.DRAFT:
                return next_ == PendingNotebookSlotStatus.SUSPENDED or next_ == PendingNotebookSlotStatus.CLOSED
            case PendingNotebookSlotStatus.PENDING:
                return next_ == PendingNotebookSlotStatus.SUSPENDED or next_ == PendingNotebookSlotStatus.CLOSED
            case PendingNotebookSlotStatus.ACTIVE:
                match next_:
                    case PendingNotebookSlotStatus.CLOSED:
                        return True
                return False
            case PendingNotebookSlotStatus.SUSPENDED:
                return next_ == PendingNotebookSlotStatus.CLOSED
        return False

    def move_to(self, next_: PendingNotebookSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending notebook slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending notebook slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(self.score + float(self.duration_minutes), 2)

    def copy(self) -> PendingNotebookSlot:
        return PendingNotebookSlot(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            currency=self.currency,
            attributes=self.attributes,
            external_ref=self.external_ref,
            duration_minutes=self.duration_minutes,
            score=self.score,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_notebook_slot(code: str, title: str) -> PendingNotebookSlot:
    """Starts a pending notebook slot in status draft."""
    return PendingNotebookSlot(
        code=code,
        title=title,
        owner_id="",
        currency="",
        attributes={},
        external_ref="",
        duration_minutes=0,
        score=0.0,
        country="",
        status=PendingNotebookSlotStatus.DRAFT,
    )


class PendingNotebookSlotRule(Protocol):
    """A rule a pending notebook slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingNotebookSlot) -> list[str]: ...


@dataclass
class PendingNotebookSlotCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingNotebookSlot) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingNotebookSlotCodePrefixRule:
    prefix: str

    def check(self, item: PendingNotebookSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingNotebookSlotCodeLengthRule:
    max_length: int

    def check(self, item: PendingNotebookSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingNotebookSlotAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: PendingNotebookSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is below minimum"]
        return []


@dataclass
class PendingNotebookSlotRequiredOwnerIdRule:
    message: str

    def check(self, item: PendingNotebookSlot) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingNotebookSlotTitleLengthRule:
    max_length: int

    def check(self, item: PendingNotebookSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingNotebookSlotValidator:
    """Runs every rule of a pending notebook slot."""

    rules: list[PendingNotebookSlotRule]

    def validate(self, item: PendingNotebookSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingNotebookSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingNotebookSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_notebook_slot_validator() -> PendingNotebookSlotValidator:
    return PendingNotebookSlotValidator(
        rules=[PendingNotebookSlotCurrencyLengthRule(max_length=64), PendingNotebookSlotCodePrefixRule(prefix="X"), PendingNotebookSlotCodeLengthRule(max_length=120), PendingNotebookSlotAllowedExternalRefRule(allowed=["manual", "capped", "scheduled"]), PendingNotebookSlotRequiredOwnerIdRule(message="pending notebook slot needs a value"), PendingNotebookSlotTitleLengthRule(max_length=3600)],
    )


class PendingNotebookSlotStore(Protocol):
    """Keeps pending notebook slots by code."""

    def find(self, code: str) -> PendingNotebookSlot | None: ...

    def save(self, item: PendingNotebookSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingNotebookSlot]: ...


@dataclass
class MemoryPendingNotebookSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingNotebookSlot]
    order: list[str]

    def find(self, code: str) -> PendingNotebookSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingNotebookSlot) -> None:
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

    def list(self) -> list[PendingNotebookSlot]:
        out: list[PendingNotebookSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_notebook_slot_store() -> PendingNotebookSlotStore:
    return MemoryPendingNotebookSlotStore(items={}, order=[])


@dataclass
class CachedPendingNotebookSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingNotebookSlotStore
    entries: dict[str, PendingNotebookSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingNotebookSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingNotebookSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingNotebookSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingNotebookSlot]:
        return self.inner.list()


def new_cached_pending_notebook_slot_store(
    inner: MemoryPendingNotebookSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingNotebookSlotStore:
    return CachedPendingNotebookSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingNotebookSlotQuery:
    """Selects pending notebook slots. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingNotebookSlot) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingNotebookSlot]) -> list[PendingNotebookSlot]:
        matched: list[PendingNotebookSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_notebook_slots(
    store: PendingNotebookSlotStore,
    query: PendingNotebookSlotQuery,
) -> list[PendingNotebookSlot]:
    return query.apply(store.list())


class PendingNotebookSlotStep(Protocol):
    """One step of the pending notebook slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingNotebookSlot, value: float) -> float: ...


@dataclass
class TieredPendingNotebookSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingNotebookSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPendingNotebookSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingNotebookSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryPendingNotebookSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PendingNotebookSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingNotebookSlotScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PendingNotebookSlot, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PendingNotebookSlotEngine:
    """Runs the pending notebook slot steps in order and keeps a trace of each."""

    steps: list[PendingNotebookSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingNotebookSlot) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingNotebookSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_notebook_slot_engine(flags: Registry) -> PendingNotebookSlotEngine:
    return PendingNotebookSlotEngine(
        steps=[TieredPendingNotebookSlotAdjuster(bounds=[3765.0, 6220.0, 7792.0, 9800.0], rates=[1.08, 1.14, 0.99, 1.08]), FlaggedPendingNotebookSlotAdjuster(flags=flags, flag="pending-notebook-slot-default", percent=1.9), CountryPendingNotebookSlotAdjuster(factors={"online": 1.24, "retail": 1.06}), PendingNotebookSlotScoreOffsetAdjuster(weight=1.31)],
        trace=[],
        floor=2.6,
        ceiling=24063.6,
    )


@dataclass
class PendingNotebookSlotView:
    """How screens and exports show a pending notebook slot."""

    code_text: str
    title: str
    owner_id: str
    currency_text: str
    external_ref: str
    duration_minutes: str
    score_text: str
    country_text: str
    status_label: str


def to_pending_notebook_slot_view(item: PendingNotebookSlot) -> PendingNotebookSlotView:
    return PendingNotebookSlotView(
        code_text=item.code,
        title=item.title,
        owner_id=item.owner_id,
        currency_text=item.currency,
        external_ref=item.external_ref,
        duration_minutes=str(item.duration_minutes),
        score_text=format(item.score, ".2f"),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_pending_notebook_slot_views(items: list[PendingNotebookSlot]) -> list[PendingNotebookSlotView]:
    views: list[PendingNotebookSlotView] = []
    for item in items:
        views.append(to_pending_notebook_slot_view(item))
    return views


def sum_pending_notebook_slot_view(view: PendingNotebookSlotView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_score = float(view.score_text)
    return float(parsed_duration_minutes) + parsed_score


@dataclass
class PendingNotebookSlotReport:
    """Totals of pending notebook slots by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_pending_notebook_slot_report(
    title: str,
    items: list[PendingNotebookSlot],
    clock: Clock,
) -> PendingNotebookSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingNotebookSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingNotebookSlotWorkflow:
    """Moves pending notebook slots through their life cycle and keeps a journal of what it did."""

    store: PendingNotebookSlotStore
    validator: PendingNotebookSlotValidator
    clock: Clock
    journal: list[str]
    engine: PendingNotebookSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending notebook slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingNotebookSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending notebook slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingNotebookSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending notebook slot {code} not found")
        result = self.engine.run(item)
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


def new_pending_notebook_slot_workflow(
    store: PendingNotebookSlotStore,
    clock: Clock,
    flags: Registry,
) -> PendingNotebookSlotWorkflow:
    return PendingNotebookSlotWorkflow(
        store=store,
        validator=default_pending_notebook_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_notebook_slot_engine(flags),
    )


def probe_pending_notebook_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-notebook-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_notebook_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_notebook_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5406.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5406.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_pending_notebook_slot(score: float) -> str:
    """Names the band a pending notebook slot score falls in."""
    if score < 4.4:
        return "low"
    if score < 64.4:
        return "critical"
    if score < 86.5:
        return "elevated"
    if score < 91.7:
        return "ok"
    return "medium"
