"""Pending tag policy ledgers: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingTagPolicyLedgerStatus(StrEnum):
    """Where a pending tag policy ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingTagPolicyLedger:
    """A pending tag policy ledger as the tag policy team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    pinned: bool
    window_days: int
    status: PendingTagPolicyLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTagPolicyLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingTagPolicyLedgerStatus) -> bool:
        match self.status:
            case PendingTagPolicyLedgerStatus.NEW:
                match next_:
                    case PendingTagPolicyLedgerStatus.QUEUED | PendingTagPolicyLedgerStatus.DONE:
                        return True
                return False
            case PendingTagPolicyLedgerStatus.QUEUED:
                return next_ == PendingTagPolicyLedgerStatus.DONE or next_ == PendingTagPolicyLedgerStatus.FAILED
            case PendingTagPolicyLedgerStatus.RUNNING:
                return next_ == PendingTagPolicyLedgerStatus.FAILED
            case PendingTagPolicyLedgerStatus.DONE:
                match next_:
                    case PendingTagPolicyLedgerStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingTagPolicyLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending tag policy ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending tag policy ledger'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> PendingTagPolicyLedger:
        return PendingTagPolicyLedger(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            pinned=self.pinned,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_tag_policy_ledger(code: str, title: str) -> PendingTagPolicyLedger:
    """Starts a pending tag policy ledger in status new."""
    return PendingTagPolicyLedger(
        code=code,
        title=title,
        attributes={},
        pinned=False,
        window_days=0,
        status=PendingTagPolicyLedgerStatus.NEW,
    )


class PendingTagPolicyLedgerRule(Protocol):
    """A rule a pending tag policy ledger must pass. Check returns its problems, or none."""

    def check(self, item: PendingTagPolicyLedger) -> list[str]: ...


@dataclass
class PendingTagPolicyLedgerCodeLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyLedgerPinnedGuardRule:
    limit: int

    def check(self, item: PendingTagPolicyLedger) -> list[str]:
        if item.pinned and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingTagPolicyLedgerRequiredCodeRule:
    message: str

    def check(self, item: PendingTagPolicyLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTagPolicyLedgerWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingTagPolicyLedger) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingTagPolicyLedgerTitleLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyLedgerRequiredTitleRule:
    message: str

    def check(self, item: PendingTagPolicyLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTagPolicyLedgerValidator:
    """Runs every rule of a pending tag policy ledger."""

    rules: list[PendingTagPolicyLedgerRule]

    def validate(self, item: PendingTagPolicyLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingTagPolicyLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTagPolicyLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_tag_policy_ledger_validator() -> PendingTagPolicyLedgerValidator:
    return PendingTagPolicyLedgerValidator(
        rules=[PendingTagPolicyLedgerCodeLengthRule(max_length=255), PendingTagPolicyLedgerPinnedGuardRule(limit=120), PendingTagPolicyLedgerRequiredCodeRule(message="pending tag policy ledger needs this field"), PendingTagPolicyLedgerWindowDaysRangeRule(min=16, max=32), PendingTagPolicyLedgerTitleLengthRule(max_length=120), PendingTagPolicyLedgerRequiredTitleRule(message="pending tag policy ledger needs a value")],
    )


class PendingTagPolicyLedgerStore(Protocol):
    """Keeps pending tag policy ledgers by code."""

    def find(self, code: str) -> PendingTagPolicyLedger | None: ...

    def save(self, item: PendingTagPolicyLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTagPolicyLedger]: ...


@dataclass
class MemoryPendingTagPolicyLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTagPolicyLedger]
    order: list[str]

    def find(self, code: str) -> PendingTagPolicyLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTagPolicyLedger) -> None:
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

    def list(self) -> list[PendingTagPolicyLedger]:
        out: list[PendingTagPolicyLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_tag_policy_ledger_store() -> PendingTagPolicyLedgerStore:
    return MemoryPendingTagPolicyLedgerStore(items={}, order=[])


@dataclass
class CachedPendingTagPolicyLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTagPolicyLedgerStore
    entries: dict[str, PendingTagPolicyLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTagPolicyLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTagPolicyLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTagPolicyLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTagPolicyLedger]:
        return self.inner.list()


def new_cached_pending_tag_policy_ledger_store(
    inner: MemoryPendingTagPolicyLedgerStore,
    ttl: int,
    clock: Clock,
) -> PendingTagPolicyLedgerStore:
    return CachedPendingTagPolicyLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTagPolicyLedgerQuery:
    """Selects pending tag policy ledgers. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTagPolicyLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTagPolicyLedger]) -> list[PendingTagPolicyLedger]:
        matched: list[PendingTagPolicyLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_tag_policy_ledgers(
    store: PendingTagPolicyLedgerStore,
    query: PendingTagPolicyLedgerQuery,
) -> list[PendingTagPolicyLedger]:
    return query.apply(store.list())


class PendingTagPolicyLedgerFactor(Protocol):
    """One step of the pending tag policy ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingTagPolicyLedger, value: float) -> float: ...


@dataclass
class CapPendingTagPolicyLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingTagPolicyLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingTagPolicyLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingTagPolicyLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingTagPolicyLedgerWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: PendingTagPolicyLedger, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PendingTagPolicyLedgerEngine:
    """Runs the pending tag policy ledger steps in order and keeps a trace of each."""

    steps: list[PendingTagPolicyLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingTagPolicyLedger) -> float:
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

    def evaluate_all(self, items: list[PendingTagPolicyLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_tag_policy_ledger_engine() -> PendingTagPolicyLedgerEngine:
    return PendingTagPolicyLedgerEngine(
        steps=[CapPendingTagPolicyLedgerAdjuster(cap=25392.0), RoundingPendingTagPolicyLedgerAdjuster(step=0.25), PendingTagPolicyLedgerWindowDaysOffsetAdjuster(weight=0.83)],
        trace=[],
        floor=4.3,
        ceiling=37146.7,
    )


@dataclass
class PendingTagPolicyLedgerView:
    """How screens and exports show a pending tag policy ledger."""

    code_text: str
    title: str
    pinned: str
    window_days: str
    status_label: str


def to_pending_tag_policy_ledger_view(item: PendingTagPolicyLedger) -> PendingTagPolicyLedgerView:
    return PendingTagPolicyLedgerView(
        code_text=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_pending_tag_policy_ledger_views(items: list[PendingTagPolicyLedger]) -> list[PendingTagPolicyLedgerView]:
    views: list[PendingTagPolicyLedgerView] = []
    for item in items:
        views.append(to_pending_tag_policy_ledger_view(item))
    return views


def sum_pending_tag_policy_ledger_view(view: PendingTagPolicyLedgerView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class PendingTagPolicyLedgerReport:
    """Totals of pending tag policy ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_pending_tag_policy_ledger_report(
    title: str,
    items: list[PendingTagPolicyLedger],
    clock: Clock,
) -> PendingTagPolicyLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingTagPolicyLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_pending_tag_policy_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_tag_policy_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_pending_tag_policy_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-tag-policy-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_tag_policy_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1194.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1194.0:
            break
        spent += amount
        accepted += 1
    return accepted
