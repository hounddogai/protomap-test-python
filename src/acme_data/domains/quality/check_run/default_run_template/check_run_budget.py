"""Check run budgets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CheckRunBudgetStatus(StrEnum):
    """Where a check run budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunBudget:
    """The record of a check run budget and its current status."""

    code: str
    label: str
    ends_at: int
    name: str
    sequence: int
    attributes: dict[str, str]
    channel: str
    dataset_id: str
    status: CheckRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunBudgetStatus) -> bool:
        match self.status:
            case CheckRunBudgetStatus.REQUESTED:
                match next_:
                    case CheckRunBudgetStatus.GRANTED | CheckRunBudgetStatus.REVOKED:
                        return True
                return False
            case CheckRunBudgetStatus.GRANTED:
                return next_ == CheckRunBudgetStatus.REVOKED or next_ == CheckRunBudgetStatus.EXPIRED
            case CheckRunBudgetStatus.REVOKED:
                match next_:
                    case CheckRunBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'check run budget'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.ends_at) - float(self.sequence), 2)

    def copy(self) -> CheckRunBudget:
        return CheckRunBudget(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            name=self.name,
            sequence=self.sequence,
            attributes=self.attributes,
            channel=self.channel,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_check_run_budget(code: str, label: str) -> CheckRunBudget:
    """Starts a check run budget in status requested."""
    return CheckRunBudget(
        code=code,
        label=label,
        ends_at=0,
        name="",
        sequence=0,
        attributes={},
        channel="",
        dataset_id="",
        status=CheckRunBudgetStatus.REQUESTED,
    )


class CheckRunBudgetRule(Protocol):
    """A rule a check run budget must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunBudget) -> list[str]: ...


@dataclass
class CheckRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: CheckRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunBudgetSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunBudget) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: CheckRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class CheckRunBudgetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunBudget) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CheckRunBudgetCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunBudgetLabelLengthRule:
    max_length: int

    def check(self, item: CheckRunBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunBudgetValidator:
    """Runs every rule of a check run budget."""

    rules: list[CheckRunBudgetRule]

    def validate(self, item: CheckRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_budget_validator() -> CheckRunBudgetValidator:
    return CheckRunBudgetValidator(
        rules=[CheckRunBudgetRequiredCodeRule(message="check run budget needs an entry"), CheckRunBudgetSequenceRangeRule(min=1000, max=1000), CheckRunBudgetAllowedNameRule(allowed=["pending", "weighted"]), CheckRunBudgetEndsAtRangeRule(min=64, max=80), CheckRunBudgetCodePrefixRule(prefix="Q"), CheckRunBudgetLabelLengthRule(max_length=32)],
    )


class CheckRunBudgetStore(Protocol):
    """Keeps check run budgets by code."""

    def find(self, code: str) -> CheckRunBudget | None: ...

    def save(self, item: CheckRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunBudget]: ...


@dataclass
class MemoryCheckRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunBudget]
    order: list[str]

    def find(self, code: str) -> CheckRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunBudget) -> None:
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

    def list(self) -> list[CheckRunBudget]:
        out: list[CheckRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_budget_store() -> CheckRunBudgetStore:
    return MemoryCheckRunBudgetStore(items={}, order=[])


@dataclass
class CachedCheckRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunBudgetStore
    entries: dict[str, CheckRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunBudget]:
        return self.inner.list()


def new_cached_check_run_budget_store(
    inner: MemoryCheckRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> CheckRunBudgetStore:
    return CachedCheckRunBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunBudgetQuery:
    """Selects check run budgets. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunBudget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunBudget]) -> list[CheckRunBudget]:
        matched: list[CheckRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_budgets(store: CheckRunBudgetStore, query: CheckRunBudgetQuery) -> list[CheckRunBudget]:
    return query.apply(store.list())


class CheckRunBudgetStep(Protocol):
    """One step of the check run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunBudget, value: float) -> float: ...


@dataclass
class MinimumCheckRunBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCheckRunBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCheckRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunBudgetEngine:
    """Runs the check run budget steps in order and keeps a trace of each."""

    steps: list[CheckRunBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunBudget) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_budget_engine(flags: Registry) -> CheckRunBudgetEngine:
    return CheckRunBudgetEngine(
        steps=[MinimumCheckRunBudgetAdjuster(minimum=31.2), CapCheckRunBudgetAdjuster(cap=31456.0), FlaggedCheckRunBudgetAdjuster(flags=flags, flag="check-run-budget-default", percent=9.8)],
        trace=[],
        floor=2.2,
        ceiling=21922.4,
    )


@dataclass
class CheckRunBudgetView:
    """How screens and exports show a check run budget."""

    code: str
    label: str
    ends_at: str
    name: str
    sequence_text: str
    channel: str
    dataset_id: str
    status_label: str


def to_check_run_budget_view(item: CheckRunBudget) -> CheckRunBudgetView:
    return CheckRunBudgetView(
        code=item.code,
        label=truncate(item.label, 80),
        ends_at=str(item.ends_at),
        name=item.name,
        sequence_text=str(item.sequence),
        channel=item.channel,
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_budget_views(items: list[CheckRunBudget]) -> list[CheckRunBudgetView]:
    views: list[CheckRunBudgetView] = []
    for item in items:
        views.append(to_check_run_budget_view(item))
    return views


def sum_check_run_budget_view(view: CheckRunBudgetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_ends_at) + float(parsed_sequence)


def normalize_check_run_budget_code(code: str) -> str:
    """Puts a check run budget code in its canonical CRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRB-"):
        return clean
    return f"CRB-{clean.replace(' ', '-')}"


def check_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def check_run_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38079.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38079.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_check_run_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
