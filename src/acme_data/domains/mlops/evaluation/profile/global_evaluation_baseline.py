"""Global evaluation baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalEvaluationBaselineStatus(StrEnum):
    """Where a global evaluation baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalEvaluationBaseline:
    """A global evaluation baseline. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    retries: int
    priority: int
    status: GlobalEvaluationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalEvaluationBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalEvaluationBaselineStatus) -> bool:
        match self.status:
            case GlobalEvaluationBaselineStatus.NEW:
                return next_ == GlobalEvaluationBaselineStatus.DONE
            case GlobalEvaluationBaselineStatus.QUEUED:
                match next_:
                    case GlobalEvaluationBaselineStatus.RUNNING | GlobalEvaluationBaselineStatus.FAILED:
                        return True
                return False
            case GlobalEvaluationBaselineStatus.RUNNING:
                match next_:
                    case GlobalEvaluationBaselineStatus.FAILED:
                        return True
                return False
            case GlobalEvaluationBaselineStatus.DONE:
                match next_:
                    case GlobalEvaluationBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalEvaluationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global evaluation baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global evaluation baseline'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.priority) - float(self.retries), 2)

    def copy(self) -> GlobalEvaluationBaseline:
        return GlobalEvaluationBaseline(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            retries=self.retries,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_evaluation_baseline(code: str, name: str) -> GlobalEvaluationBaseline:
    """Starts a global evaluation baseline in status new."""
    return GlobalEvaluationBaseline(
        code=code,
        name=name,
        checksum="",
        retries=0,
        priority=0,
        status=GlobalEvaluationBaselineStatus.NEW,
    )


class GlobalEvaluationBaselineRule(Protocol):
    """A rule a global evaluation baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalEvaluationBaseline) -> list[str]: ...


@dataclass
class GlobalEvaluationBaselineChecksumLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationBaseline) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationBaselineCodePrefixRule:
    prefix: str

    def check(self, item: GlobalEvaluationBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalEvaluationBaselineNameLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationBaselineCodeLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationBaselineRequiredCodeRule:
    message: str

    def check(self, item: GlobalEvaluationBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationBaselineRequiredNameRule:
    message: str

    def check(self, item: GlobalEvaluationBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationBaselineValidator:
    """Runs every rule of a global evaluation baseline."""

    rules: list[GlobalEvaluationBaselineRule]

    def validate(self, item: GlobalEvaluationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalEvaluationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalEvaluationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_evaluation_baseline_validator() -> GlobalEvaluationBaselineValidator:
    return GlobalEvaluationBaselineValidator(
        rules=[GlobalEvaluationBaselineChecksumLengthRule(max_length=120), GlobalEvaluationBaselineCodePrefixRule(prefix="X"), GlobalEvaluationBaselineNameLengthRule(max_length=1000), GlobalEvaluationBaselineCodeLengthRule(max_length=1000), GlobalEvaluationBaselineRequiredCodeRule(message="global evaluation baseline needs this field"), GlobalEvaluationBaselineRequiredNameRule(message="global evaluation baseline needs a value")],
    )


class GlobalEvaluationBaselineStore(Protocol):
    """Keeps global evaluation baselines by code."""

    def find(self, code: str) -> GlobalEvaluationBaseline | None: ...

    def save(self, item: GlobalEvaluationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalEvaluationBaseline]: ...


@dataclass
class MemoryGlobalEvaluationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalEvaluationBaseline]
    order: list[str]

    def find(self, code: str) -> GlobalEvaluationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalEvaluationBaseline) -> None:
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

    def list(self) -> list[GlobalEvaluationBaseline]:
        out: list[GlobalEvaluationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_evaluation_baseline_store() -> GlobalEvaluationBaselineStore:
    return MemoryGlobalEvaluationBaselineStore(items={}, order=[])


@dataclass
class CachedGlobalEvaluationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalEvaluationBaselineStore
    entries: dict[str, GlobalEvaluationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalEvaluationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalEvaluationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalEvaluationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalEvaluationBaseline]:
        return self.inner.list()


def new_cached_global_evaluation_baseline_store(
    inner: MemoryGlobalEvaluationBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlobalEvaluationBaselineStore:
    return CachedGlobalEvaluationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalEvaluationBaselineQuery:
    """Selects global evaluation baselines. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalEvaluationBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalEvaluationBaseline]) -> list[GlobalEvaluationBaseline]:
        matched: list[GlobalEvaluationBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_evaluation_baselines(
    store: GlobalEvaluationBaselineStore,
    query: GlobalEvaluationBaselineQuery,
) -> list[GlobalEvaluationBaseline]:
    return query.apply(store.list())


class GlobalEvaluationBaselineModifier(Protocol):
    """One step of the global evaluation baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalEvaluationBaseline, value: float) -> float: ...


@dataclass
class FlaggedGlobalEvaluationBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalEvaluationBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalEvaluationBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalEvaluationBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalEvaluationBaselineRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: GlobalEvaluationBaseline, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingGlobalEvaluationBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalEvaluationBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalEvaluationBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalEvaluationBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalEvaluationBaselineEngine:
    """Runs the global evaluation baseline steps in order and keeps a trace of each."""

    steps: list[GlobalEvaluationBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalEvaluationBaseline) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalEvaluationBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_evaluation_baseline_engine(flags: Registry) -> GlobalEvaluationBaselineEngine:
    return GlobalEvaluationBaselineEngine(
        steps=[FlaggedGlobalEvaluationBaselineAdjuster(flags=flags, flag="global-evaluation-baseline-default", percent=0.7), MinimumGlobalEvaluationBaselineAdjuster(minimum=7.6), GlobalEvaluationBaselineRetriesOffsetAdjuster(weight=1.83), RoundingGlobalEvaluationBaselineAdjuster(step=0.5), CapGlobalEvaluationBaselineAdjuster(cap=4516.0)],
        trace=[],
        floor=3.1,
        ceiling=42248.3,
    )


@dataclass
class GlobalEvaluationBaselineView:
    """How screens and exports show a global evaluation baseline."""

    code_text: str
    name_text: str
    checksum: str
    retries_text: str
    priority_text: str
    status_label: str


def to_global_evaluation_baseline_view(item: GlobalEvaluationBaseline) -> GlobalEvaluationBaselineView:
    return GlobalEvaluationBaselineView(
        code_text=truncate(item.code, 40),
        name_text=truncate(item.name, 40),
        checksum=truncate(item.checksum, 80),
        retries_text=str(item.retries),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_global_evaluation_baseline_views(
    items: list[GlobalEvaluationBaseline],
) -> list[GlobalEvaluationBaselineView]:
    views: list[GlobalEvaluationBaselineView] = []
    for item in items:
        views.append(to_global_evaluation_baseline_view(item))
    return views


def sum_global_evaluation_baseline_view(view: GlobalEvaluationBaselineView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_retries) + float(parsed_priority)


@dataclass
class GlobalEvaluationBaselineReport:
    """Totals of global evaluation baselines by name."""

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


def build_global_evaluation_baseline_report(
    title: str,
    items: list[GlobalEvaluationBaseline],
    clock: Clock,
) -> GlobalEvaluationBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalEvaluationBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalEvaluationBaselineDesk:
    """Moves global evaluation baselines through their life cycle and keeps a journal of what it did."""

    store: GlobalEvaluationBaselineStore
    validator: GlobalEvaluationBaselineValidator
    clock: Clock
    journal: list[str]
    engine: GlobalEvaluationBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalEvaluationBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalEvaluationBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_global_evaluation_baseline_desk(
    store: GlobalEvaluationBaselineStore,
    clock: Clock,
    flags: Registry,
) -> GlobalEvaluationBaselineDesk:
    return GlobalEvaluationBaselineDesk(
        store=store,
        validator=default_global_evaluation_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_global_evaluation_baseline_engine(flags),
    )


def normalize_global_evaluation_baseline_code(code: str) -> str:
    """Puts a global evaluation baseline code in its canonical GEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEB-"):
        return clean
    return f"GEB-{clean.replace(' ', '-')}"


def global_evaluation_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7689.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7689.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_evaluation_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def global_evaluation_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
