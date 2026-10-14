"""Check run windows: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CheckRunWindowStatus(StrEnum):
    """Where a check run window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunWindow:
    """One check run window, with what the planners need to act on it."""

    code: str
    title: str
    null_ratio: float
    batch_size: int
    locale: str
    label: str
    capacity: int
    freshness_hours: int
    status: CheckRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunWindowStatus) -> bool:
        match self.status:
            case CheckRunWindowStatus.REQUESTED:
                match next_:
                    case CheckRunWindowStatus.GRANTED | CheckRunWindowStatus.REVOKED:
                        return True
                return False
            case CheckRunWindowStatus.GRANTED:
                match next_:
                    case CheckRunWindowStatus.REVOKED | CheckRunWindowStatus.EXPIRED:
                        return True
                return False
            case CheckRunWindowStatus.REVOKED:
                return next_ == CheckRunWindowStatus.EXPIRED
        return False

    def move_to(self, next_: CheckRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'check run window'} {self.code}"

    def effective_value(self) -> float:
        return round(self.null_ratio + float(self.freshness_hours), 2)

    def copy(self) -> CheckRunWindow:
        return CheckRunWindow(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            batch_size=self.batch_size,
            locale=self.locale,
            label=self.label,
            capacity=self.capacity,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_check_run_window(code: str, title: str) -> CheckRunWindow:
    """Starts a check run window in status requested."""
    return CheckRunWindow(
        code=code,
        title=title,
        null_ratio=0.0,
        batch_size=0,
        locale="",
        label="",
        capacity=0,
        freshness_hours=0,
        status=CheckRunWindowStatus.REQUESTED,
    )


class CheckRunWindowRule(Protocol):
    """A rule a check run window must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunWindow) -> list[str]: ...


@dataclass
class CheckRunWindowCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunWindow) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class CheckRunWindowCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunWindowCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunWindowRequiredCodeRule:
    message: str

    def check(self, item: CheckRunWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunWindowValidator:
    """Runs every rule of a check run window."""

    rules: list[CheckRunWindowRule]

    def validate(self, item: CheckRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_window_validator() -> CheckRunWindowValidator:
    return CheckRunWindowValidator(
        rules=[CheckRunWindowCapacityRangeRule(min=255, max=255), CheckRunWindowCodePrefixRule(prefix="Q"), CheckRunWindowCodeLengthRule(max_length=64), CheckRunWindowRequiredCodeRule(message="check run window needs a value")],
    )


class CheckRunWindowStore(Protocol):
    """Keeps check run windows by code."""

    def find(self, code: str) -> CheckRunWindow | None: ...

    def save(self, item: CheckRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunWindow]: ...


@dataclass
class MemoryCheckRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunWindow]
    order: list[str]

    def find(self, code: str) -> CheckRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunWindow) -> None:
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

    def list(self) -> list[CheckRunWindow]:
        out: list[CheckRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_window_store() -> CheckRunWindowStore:
    return MemoryCheckRunWindowStore(items={}, order=[])


@dataclass
class CachedCheckRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunWindowStore
    entries: dict[str, CheckRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunWindow]:
        return self.inner.list()


def new_cached_check_run_window_store(
    inner: MemoryCheckRunWindowStore,
    ttl: int,
    clock: Clock,
) -> CheckRunWindowStore:
    return CachedCheckRunWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunWindowQuery:
    """Selects check run windows. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunWindow) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunWindow]) -> list[CheckRunWindow]:
        matched: list[CheckRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_windows(store: CheckRunWindowStore, query: CheckRunWindowQuery) -> list[CheckRunWindow]:
    return query.apply(store.list())


class CheckRunWindowFactor(Protocol):
    """One step of the check run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunWindow, value: float) -> float: ...


@dataclass
class LocaleCheckRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CheckRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCheckRunWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCheckRunWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunWindowEngine:
    """Runs the check run window steps in order and keeps a trace of each."""

    steps: list[CheckRunWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CheckRunWindow) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_check_run_window_engine() -> CheckRunWindowEngine:
    return CheckRunWindowEngine(
        steps=[LocaleCheckRunWindowAdjuster(factors={"online": 1.0, "east": 1.32}), CapCheckRunWindowAdjuster(cap=31713.0), MinimumCheckRunWindowAdjuster(minimum=24.1)],
        trace=[],
        floor=2.4,
        ceiling=34773.9,
    )


@dataclass
class CheckRunWindowView:
    """How screens and exports show a check run window."""

    code: str
    title: str
    null_ratio_text: str
    batch_size: str
    locale: str
    label: str
    capacity: str
    freshness_hours: str
    status_label: str


def to_check_run_window_view(item: CheckRunWindow) -> CheckRunWindowView:
    return CheckRunWindowView(
        code=item.code,
        title=item.title,
        null_ratio_text=format(item.null_ratio, ".2f"),
        batch_size=str(item.batch_size),
        locale=truncate(item.locale, 120),
        label=item.label,
        capacity=str(item.capacity),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_window_views(items: list[CheckRunWindow]) -> list[CheckRunWindowView]:
    views: list[CheckRunWindowView] = []
    for item in items:
        views.append(to_check_run_window_view(item))
    return views


def sum_check_run_window_view(view: CheckRunWindowView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_batch_size = int(view.batch_size)
    parsed_capacity = int(view.capacity)
    return parsed_null_ratio + float(parsed_batch_size) + float(parsed_capacity)


@dataclass
class CheckRunWindowReport:
    """Totals of check run windows by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_check_run_window_report(title: str, items: list[CheckRunWindow], clock: Clock) -> CheckRunWindowReport:
    groups: dict[str, list[CheckRunWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CheckRunWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return CheckRunWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_check_run_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_check_run_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
