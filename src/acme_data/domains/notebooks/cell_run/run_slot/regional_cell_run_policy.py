"""Regional cell run policies: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalCellRunPolicyStatus(StrEnum):
    """Where a regional cell run policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalCellRunPolicy:
    """One regional cell run policy, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    pinned: bool
    window_days: int
    country: str
    contact_email: str
    priority: int
    minimum: float
    row_count: int
    status: RegionalCellRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCellRunPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalCellRunPolicyStatus) -> bool:
        match self.status:
            case RegionalCellRunPolicyStatus.OPEN:
                match next_:
                    case RegionalCellRunPolicyStatus.REOPENED:
                        return True
                return False
            case RegionalCellRunPolicyStatus.IN_REVIEW:
                match next_:
                    case RegionalCellRunPolicyStatus.ARCHIVED:
                        return True
                return False
            case RegionalCellRunPolicyStatus.RESOLVED:
                match next_:
                    case RegionalCellRunPolicyStatus.REOPENED | RegionalCellRunPolicyStatus.ARCHIVED:
                        return True
                return False
            case RegionalCellRunPolicyStatus.REOPENED:
                match next_:
                    case RegionalCellRunPolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCellRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cell run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.row_count) + float(self.priority), 2)

    def copy(self) -> RegionalCellRunPolicy:
        return RegionalCellRunPolicy(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            pinned=self.pinned,
            window_days=self.window_days,
            country=self.country,
            contact_email=self.contact_email,
            priority=self.priority,
            minimum=self.minimum,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_cell_run_policy(code: str, label: str) -> RegionalCellRunPolicy:
    """Starts a regional cell run policy in status open."""
    return RegionalCellRunPolicy(
        code=code,
        label=label,
        floor_value=0.0,
        pinned=False,
        window_days=0,
        country="",
        contact_email="",
        priority=0,
        minimum=0.0,
        row_count=0,
        status=RegionalCellRunPolicyStatus.OPEN,
    )


class RegionalCellRunPolicyRule(Protocol):
    """A rule a regional cell run policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCellRunPolicy) -> list[str]: ...


@dataclass
class RegionalCellRunPolicyPinnedGuardRule:
    limit: float

    def check(self, item: RegionalCellRunPolicy) -> list[str]:
        if item.pinned and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RegionalCellRunPolicyMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCellRunPolicy) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class RegionalCellRunPolicyContactEmailLengthRule:
    max_length: int

    def check(self, item: RegionalCellRunPolicy) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCellRunPolicyWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCellRunPolicy) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RegionalCellRunPolicyValidator:
    """Runs every rule of a regional cell run policy."""

    rules: list[RegionalCellRunPolicyRule]

    def validate(self, item: RegionalCellRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCellRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCellRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cell_run_policy_validator() -> RegionalCellRunPolicyValidator:
    return RegionalCellRunPolicyValidator(
        rules=[RegionalCellRunPolicyPinnedGuardRule(limit=8.3), RegionalCellRunPolicyMinimumRangeRule(min=0.6, max=745.6), RegionalCellRunPolicyContactEmailLengthRule(max_length=64), RegionalCellRunPolicyWindowDaysRangeRule(min=16, max=64)],
    )


class RegionalCellRunPolicyStore(Protocol):
    """Keeps regional cell run policies by code."""

    def find(self, code: str) -> RegionalCellRunPolicy | None: ...

    def save(self, item: RegionalCellRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCellRunPolicy]: ...


@dataclass
class MemoryRegionalCellRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCellRunPolicy]
    order: list[str]

    def find(self, code: str) -> RegionalCellRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCellRunPolicy) -> None:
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

    def list(self) -> list[RegionalCellRunPolicy]:
        out: list[RegionalCellRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cell_run_policy_store() -> RegionalCellRunPolicyStore:
    return MemoryRegionalCellRunPolicyStore(items={}, order=[])


@dataclass
class CachedRegionalCellRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCellRunPolicyStore
    entries: dict[str, RegionalCellRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCellRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCellRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCellRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCellRunPolicy]:
        return self.inner.list()


def new_cached_regional_cell_run_policy_store(
    inner: MemoryRegionalCellRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalCellRunPolicyStore:
    return CachedRegionalCellRunPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCellRunPolicyQuery:
    """Selects regional cell run policies. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCellRunPolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCellRunPolicy]) -> list[RegionalCellRunPolicy]:
        matched: list[RegionalCellRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cell_run_policies(
    store: RegionalCellRunPolicyStore,
    query: RegionalCellRunPolicyQuery,
) -> list[RegionalCellRunPolicy]:
    return query.apply(store.list())


class RegionalCellRunPolicyStep(Protocol):
    """One step of the regional cell run policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCellRunPolicy, value: float) -> float: ...


@dataclass
class FlaggedRegionalCellRunPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCellRunPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCellRunPolicyMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: RegionalCellRunPolicy, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumRegionalCellRunPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCellRunPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalCellRunPolicyEngine:
    """Runs the regional cell run policy steps in order and keeps a trace of each."""

    steps: list[RegionalCellRunPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalCellRunPolicy) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[RegionalCellRunPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_cell_run_policy_engine(flags: Registry) -> RegionalCellRunPolicyEngine:
    return RegionalCellRunPolicyEngine(
        steps=[FlaggedRegionalCellRunPolicyAdjuster(flags=flags, flag="regional-cell-run-policy-legacy", percent=1.7), RegionalCellRunPolicyMinimumOffsetAdjuster(weight=1.16), MinimumRegionalCellRunPolicyAdjuster(minimum=28.5)],
        trace=[],
        floor=2.4,
        ceiling=40624.1,
    )


@dataclass
class RegionalCellRunPolicyView:
    """How screens and exports show a regional cell run policy."""

    code_text: str
    label_text: str
    floor_value: str
    pinned: str
    window_days: str
    country: str
    contact_email_text: str
    priority_text: str
    minimum: str
    row_count: str
    status_label: str


def to_regional_cell_run_policy_view(item: RegionalCellRunPolicy) -> RegionalCellRunPolicyView:
    return RegionalCellRunPolicyView(
        code_text=item.code,
        label_text=item.label,
        floor_value=format(item.floor_value, ".2f"),
        pinned=f"{item.pinned}",
        window_days=str(item.window_days),
        country=item.country,
        contact_email_text=truncate(item.contact_email, 64),
        priority_text=str(item.priority),
        minimum=format(item.minimum, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_regional_cell_run_policy_views(items: list[RegionalCellRunPolicy]) -> list[RegionalCellRunPolicyView]:
    views: list[RegionalCellRunPolicyView] = []
    for item in items:
        views.append(to_regional_cell_run_policy_view(item))
    return views


def sum_regional_cell_run_policy_view(view: RegionalCellRunPolicyView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_window_days = int(view.window_days)
    parsed_priority = int(view.priority_text)
    return parsed_floor_value + float(parsed_window_days) + float(parsed_priority)


@dataclass
class RegionalCellRunPolicyDesk:
    """Moves regional cell run policies through their life cycle and keeps a journal of what it did."""

    store: RegionalCellRunPolicyStore
    validator: RegionalCellRunPolicyValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCellRunPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCellRunPolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCellRunPolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run policy {code} not found")
        result = self.engine.evaluate(item)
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


def new_regional_cell_run_policy_desk(
    store: RegionalCellRunPolicyStore,
    clock: Clock,
    flags: Registry,
) -> RegionalCellRunPolicyDesk:
    return RegionalCellRunPolicyDesk(
        store=store,
        validator=default_regional_cell_run_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_cell_run_policy_engine(flags),
    )


def normalize_regional_cell_run_policy_code(code: str) -> str:
    """Puts a regional cell run policy code in its canonical RCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRP-"):
        return clean
    return f"RCRP-{clean.replace(' ', '-')}"


def probe_regional_cell_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-cell-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
