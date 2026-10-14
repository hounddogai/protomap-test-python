"""Rolling budget drafts: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingBudgetDraftStatus(StrEnum):
    """Where a rolling budget draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingBudgetDraft:
    """A rolling budget draft as the budget team keeps it."""

    code: str
    name: str
    threshold: float
    retries: int
    priority: int
    status: RollingBudgetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBudgetDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingBudgetDraftStatus) -> bool:
        match self.status:
            case RollingBudgetDraftStatus.PROPOSED:
                match next_:
                    case RollingBudgetDraftStatus.REJECTED:
                        return True
                return False
            case RollingBudgetDraftStatus.APPROVED:
                match next_:
                    case RollingBudgetDraftStatus.REJECTED:
                        return True
                return False
            case RollingBudgetDraftStatus.REJECTED:
                return next_ == RollingBudgetDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingBudgetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling budget draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.retries) + float(self.priority), 2)

    def copy(self) -> RollingBudgetDraft:
        return RollingBudgetDraft(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            retries=self.retries,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_budget_draft(code: str, name: str) -> RollingBudgetDraft:
    """Starts a rolling budget draft in status proposed."""
    return RollingBudgetDraft(
        code=code,
        name=name,
        threshold=0.0,
        retries=0,
        priority=0,
        status=RollingBudgetDraftStatus.PROPOSED,
    )


class RollingBudgetDraftRule(Protocol):
    """A rule a rolling budget draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingBudgetDraft) -> list[str]: ...


@dataclass
class RollingBudgetDraftRequiredCodeRule:
    message: str

    def check(self, item: RollingBudgetDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBudgetDraftNameLengthRule:
    max_length: int

    def check(self, item: RollingBudgetDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingBudgetDraftRequiredNameRule:
    message: str

    def check(self, item: RollingBudgetDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBudgetDraftValidator:
    """Runs every rule of a rolling budget draft."""

    rules: list[RollingBudgetDraftRule]

    def validate(self, item: RollingBudgetDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingBudgetDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingBudgetDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_budget_draft_validator() -> RollingBudgetDraftValidator:
    return RollingBudgetDraftValidator(
        rules=[RollingBudgetDraftRequiredCodeRule(message="rolling budget draft needs an entry"), RollingBudgetDraftNameLengthRule(max_length=80), RollingBudgetDraftRequiredNameRule(message="rolling budget draft needs an entry")],
    )


class RollingBudgetDraftStore(Protocol):
    """Keeps rolling budget drafts by code."""

    def find(self, code: str) -> RollingBudgetDraft | None: ...

    def save(self, item: RollingBudgetDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingBudgetDraft]: ...


@dataclass
class MemoryRollingBudgetDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingBudgetDraft]
    order: list[str]

    def find(self, code: str) -> RollingBudgetDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingBudgetDraft) -> None:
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

    def list(self) -> list[RollingBudgetDraft]:
        out: list[RollingBudgetDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_budget_draft_store() -> RollingBudgetDraftStore:
    return MemoryRollingBudgetDraftStore(items={}, order=[])


@dataclass
class CachedRollingBudgetDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingBudgetDraftStore
    entries: dict[str, RollingBudgetDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingBudgetDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingBudgetDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingBudgetDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingBudgetDraft]:
        return self.inner.list()


def new_cached_rolling_budget_draft_store(
    inner: MemoryRollingBudgetDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingBudgetDraftStore:
    return CachedRollingBudgetDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingBudgetDraftQuery:
    """Selects rolling budget drafts. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingBudgetDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingBudgetDraft]) -> list[RollingBudgetDraft]:
        matched: list[RollingBudgetDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_budget_drafts(
    store: RollingBudgetDraftStore,
    query: RollingBudgetDraftQuery,
) -> list[RollingBudgetDraft]:
    return query.apply(store.list())


class RollingBudgetDraftStep(Protocol):
    """One step of the rolling budget draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingBudgetDraft, value: float) -> float: ...


@dataclass
class RoundingRollingBudgetDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingBudgetDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingBudgetDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingBudgetDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRollingBudgetDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingBudgetDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingBudgetDraftEngine:
    """Runs the rolling budget draft steps in order and keeps a trace of each."""

    steps: list[RollingBudgetDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingBudgetDraft) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingBudgetDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_budget_draft_engine() -> RollingBudgetDraftEngine:
    return RollingBudgetDraftEngine(
        steps=[RoundingRollingBudgetDraftAdjuster(step=0.05), PercentRollingBudgetDraftAdjuster(percent=-22.4), NameRollingBudgetDraftAdjuster(factors={"west": 1.02, "north": 1.1})],
        trace=[],
        floor=2.3,
        ceiling=65470.9,
    )


@dataclass
class RollingBudgetDraftReport:
    """Totals of rolling budget drafts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_budget_draft_report(
    title: str,
    items: list[RollingBudgetDraft],
    clock: Clock,
) -> RollingBudgetDraftReport:
    groups: dict[str, list[RollingBudgetDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingBudgetDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RollingBudgetDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingBudgetDraftService:
    """Moves rolling budget drafts through their life cycle and keeps a journal of what it did."""

    store: RollingBudgetDraftStore
    validator: RollingBudgetDraftValidator
    clock: Clock
    journal: list[str]
    engine: RollingBudgetDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling budget draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingBudgetDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling budget draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingBudgetDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling budget draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_rolling_budget_draft_service(store: RollingBudgetDraftStore, clock: Clock) -> RollingBudgetDraftService:
    return RollingBudgetDraftService(
        store=store,
        validator=default_rolling_budget_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_budget_draft_engine(),
    )


def rolling_budget_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def rolling_budget_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_budget_draft_code(code: str) -> str:
    """Puts a rolling budget draft code in its canonical RBD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBD-"):
        return clean
    return f"RBD-{clean.replace(' ', '-')}"


def probe_rolling_budget_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-budget-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
