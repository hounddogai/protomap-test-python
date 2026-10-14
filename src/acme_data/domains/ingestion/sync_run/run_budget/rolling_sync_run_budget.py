"""Rolling sync run budgets: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.score.capped_sync_run_draft import CappedSyncRunDraft
from acme_data.domains.ingestion.sync_run.score.sync_run_score import sync_run_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingSyncRunBudgetStatus(StrEnum):
    """Where a rolling sync run budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingSyncRunBudget:
    """One rolling sync run budget, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    feature_name: str
    attempts: int
    phone: str
    locale: str
    status: RollingSyncRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunBudgetStatus) -> bool:
        match self.status:
            case RollingSyncRunBudgetStatus.PROPOSED:
                return next_ == RollingSyncRunBudgetStatus.REJECTED
            case RollingSyncRunBudgetStatus.APPROVED:
                return next_ == RollingSyncRunBudgetStatus.REJECTED or next_ == RollingSyncRunBudgetStatus.WITHDRAWN
            case RollingSyncRunBudgetStatus.REJECTED:
                match next_:
                    case RollingSyncRunBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingSyncRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> RollingSyncRunBudget:
        return RollingSyncRunBudget(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            feature_name=self.feature_name,
            attempts=self.attempts,
            phone=self.phone,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_sync_run_budget(code: str, title: str) -> RollingSyncRunBudget:
    """Starts a rolling sync run budget in status proposed."""
    return RollingSyncRunBudget(
        code=code,
        title=title,
        job_id="",
        feature_name="",
        attempts=0,
        phone="",
        locale="",
        status=RollingSyncRunBudgetStatus.PROPOSED,
    )


class RollingSyncRunBudgetRule(Protocol):
    """A rule a rolling sync run budget must pass. Check returns its problems, or none."""

    def check(self, item: RollingSyncRunBudget) -> list[str]: ...


@dataclass
class RollingSyncRunBudgetCodePrefixRule:
    prefix: str

    def check(self, item: RollingSyncRunBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingSyncRunBudgetAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: RollingSyncRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is missing"]
        return []


@dataclass
class RollingSyncRunBudgetCodeLengthRule:
    max_length: int

    def check(self, item: RollingSyncRunBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSyncRunBudgetRequiredTitleRule:
    message: str

    def check(self, item: RollingSyncRunBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunBudgetValidator:
    """Runs every rule of a rolling sync run budget."""

    rules: list[RollingSyncRunBudgetRule]

    def validate(self, item: RollingSyncRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSyncRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSyncRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_sync_run_budget_validator() -> RollingSyncRunBudgetValidator:
    return RollingSyncRunBudgetValidator(
        rules=[RollingSyncRunBudgetCodePrefixRule(prefix="X"), RollingSyncRunBudgetAllowedPhoneRule(allowed=[]), RollingSyncRunBudgetCodeLengthRule(max_length=3600), RollingSyncRunBudgetRequiredTitleRule(message="rolling sync run budget needs a value")],
    )


class RollingSyncRunBudgetStore(Protocol):
    """Keeps rolling sync run budgets by code."""

    def find(self, code: str) -> RollingSyncRunBudget | None: ...

    def save(self, item: RollingSyncRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSyncRunBudget]: ...


@dataclass
class MemoryRollingSyncRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSyncRunBudget]
    order: list[str]

    def find(self, code: str) -> RollingSyncRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSyncRunBudget) -> None:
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

    def list(self) -> list[RollingSyncRunBudget]:
        out: list[RollingSyncRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_sync_run_budget_store() -> RollingSyncRunBudgetStore:
    return MemoryRollingSyncRunBudgetStore(items={}, order=[])


@dataclass
class CachedRollingSyncRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSyncRunBudgetStore
    entries: dict[str, RollingSyncRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSyncRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSyncRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSyncRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSyncRunBudget]:
        return self.inner.list()


def new_cached_rolling_sync_run_budget_store(
    inner: MemoryRollingSyncRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> RollingSyncRunBudgetStore:
    return CachedRollingSyncRunBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSyncRunBudgetQuery:
    """Selects rolling sync run budgets. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSyncRunBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSyncRunBudget]) -> list[RollingSyncRunBudget]:
        matched: list[RollingSyncRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_sync_run_budgets(
    store: RollingSyncRunBudgetStore,
    query: RollingSyncRunBudgetQuery,
) -> list[RollingSyncRunBudget]:
    return query.apply(store.list())


class RollingSyncRunBudgetAdjuster(Protocol):
    """One step of the rolling sync run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSyncRunBudget, value: float) -> float: ...


@dataclass
class RollingSyncRunBudgetAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RollingSyncRunBudget, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RoundingRollingSyncRunBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingSyncRunBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingSyncRunBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingSyncRunBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingSyncRunBudgetEngine:
    """Runs the rolling sync run budget steps in order and keeps a trace of each."""

    steps: list[RollingSyncRunBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingSyncRunBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingSyncRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_sync_run_budget_engine() -> RollingSyncRunBudgetEngine:
    return RollingSyncRunBudgetEngine(
        steps=[RollingSyncRunBudgetAttemptsOffsetAdjuster(weight=0.48), RoundingRollingSyncRunBudgetAdjuster(step=1.0), CapRollingSyncRunBudgetAdjuster(cap=24977.0)],
        trace=[],
        floor=3.3,
        ceiling=97368.7,
    )


@dataclass
class RollingSyncRunBudgetService:
    """Moves rolling sync run budgets through their life cycle and keeps a journal of what it did."""

    store: RollingSyncRunBudgetStore
    validator: RollingSyncRunBudgetValidator
    clock: Clock
    journal: list[str]
    engine: RollingSyncRunBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingSyncRunBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingSyncRunBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run budget {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_rolling_sync_run_budget_service(
    store: RollingSyncRunBudgetStore,
    clock: Clock,
) -> RollingSyncRunBudgetService:
    return RollingSyncRunBudgetService(
        store=store,
        validator=default_rolling_sync_run_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_sync_run_budget_engine(),
    )


def rolling_sync_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_rolling_sync_run_budget_code(code: str) -> str:
    """Puts a rolling sync run budget code in its canonical RSRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRB-"):
        return clean
    return f"RSRB-{clean.replace(' ', '-')}"


def probe_rolling_sync_run_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-sync-run-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_sync_run_drafts_for_budget(items: list[CappedSyncRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_sync_run_budgets_from_draft(items: list[CappedSyncRunDraft]) -> list[RollingSyncRunBudget]:
    out: list[RollingSyncRunBudget] = []
    for item in items:
        derived = new_rolling_sync_run_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_rolling_sync_run_budget(item: RollingSyncRunBudget) -> float:
    return sync_run_score_weight(1, True)
