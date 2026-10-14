"""Global budget agreements: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalBudgetAgreementStatus(StrEnum):
    """Where a global budget agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalBudgetAgreement:
    """A global budget agreement. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    approved: bool
    grace_days: int
    feature_name: str
    sample_rate: float
    attempts: int
    status: GlobalBudgetAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBudgetAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalBudgetAgreementStatus) -> bool:
        match self.status:
            case GlobalBudgetAgreementStatus.CREATED:
                return next_ == GlobalBudgetAgreementStatus.RETIRED
            case GlobalBudgetAgreementStatus.VALIDATED:
                match next_:
                    case GlobalBudgetAgreementStatus.PUBLISHED | GlobalBudgetAgreementStatus.RETIRED:
                        return True
                return False
            case GlobalBudgetAgreementStatus.PUBLISHED:
                match next_:
                    case GlobalBudgetAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalBudgetAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global budget agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.sample_rate - float(self.grace_days), 2)

    def copy(self) -> GlobalBudgetAgreement:
        return GlobalBudgetAgreement(
            code=self.code,
            title=self.title,
            notes=self.notes,
            approved=self.approved,
            grace_days=self.grace_days,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_budget_agreement(code: str, title: str) -> GlobalBudgetAgreement:
    """Starts a global budget agreement in status created."""
    return GlobalBudgetAgreement(
        code=code,
        title=title,
        notes="",
        approved=False,
        grace_days=0,
        feature_name="",
        sample_rate=0.0,
        attempts=0,
        status=GlobalBudgetAgreementStatus.CREATED,
    )


class GlobalBudgetAgreementRule(Protocol):
    """A rule a global budget agreement must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBudgetAgreement) -> list[str]: ...


@dataclass
class GlobalBudgetAgreementApprovedGuardRule:
    limit: int

    def check(self, item: GlobalBudgetAgreement) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class GlobalBudgetAgreementRequiredNotesRule:
    message: str

    def check(self, item: GlobalBudgetAgreement) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetAgreementCodePrefixRule:
    prefix: str

    def check(self, item: GlobalBudgetAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalBudgetAgreementFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetAgreement) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetAgreementValidator:
    """Runs every rule of a global budget agreement."""

    rules: list[GlobalBudgetAgreementRule]

    def validate(self, item: GlobalBudgetAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalBudgetAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBudgetAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_budget_agreement_validator() -> GlobalBudgetAgreementValidator:
    return GlobalBudgetAgreementValidator(
        rules=[GlobalBudgetAgreementApprovedGuardRule(limit=255), GlobalBudgetAgreementRequiredNotesRule(message="global budget agreement needs this field"), GlobalBudgetAgreementCodePrefixRule(prefix="OPS"), GlobalBudgetAgreementFeatureNameLengthRule(max_length=120)],
    )


class GlobalBudgetAgreementStore(Protocol):
    """Keeps global budget agreements by code."""

    def find(self, code: str) -> GlobalBudgetAgreement | None: ...

    def save(self, item: GlobalBudgetAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBudgetAgreement]: ...


@dataclass
class MemoryGlobalBudgetAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBudgetAgreement]
    order: list[str]

    def find(self, code: str) -> GlobalBudgetAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBudgetAgreement) -> None:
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

    def list(self) -> list[GlobalBudgetAgreement]:
        out: list[GlobalBudgetAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_budget_agreement_store() -> GlobalBudgetAgreementStore:
    return MemoryGlobalBudgetAgreementStore(items={}, order=[])


@dataclass
class CachedGlobalBudgetAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBudgetAgreementStore
    entries: dict[str, GlobalBudgetAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBudgetAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBudgetAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBudgetAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBudgetAgreement]:
        return self.inner.list()


def new_cached_global_budget_agreement_store(
    inner: MemoryGlobalBudgetAgreementStore,
    ttl: int,
    clock: Clock,
) -> GlobalBudgetAgreementStore:
    return CachedGlobalBudgetAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBudgetAgreementQuery:
    """Selects global budget agreements. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBudgetAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBudgetAgreement]) -> list[GlobalBudgetAgreement]:
        matched: list[GlobalBudgetAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_budget_agreements(
    store: GlobalBudgetAgreementStore,
    query: GlobalBudgetAgreementQuery,
) -> list[GlobalBudgetAgreement]:
    return query.apply(store.list())


class GlobalBudgetAgreementFactor(Protocol):
    """One step of the global budget agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float: ...


@dataclass
class TieredGlobalBudgetAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalBudgetAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalBudgetAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalBudgetAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalBudgetAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleGlobalBudgetAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalBudgetAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalBudgetAgreementEngine:
    """Runs the global budget agreement steps in order and keeps a trace of each."""

    steps: list[GlobalBudgetAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalBudgetAgreement) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[GlobalBudgetAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_budget_agreement_engine(flags: Registry) -> GlobalBudgetAgreementEngine:
    return GlobalBudgetAgreementEngine(
        steps=[TieredGlobalBudgetAgreementAdjuster(bounds=[231.0, 1636.0], rates=[0.95, 1.11]), MinimumGlobalBudgetAgreementAdjuster(minimum=2.3), FlaggedGlobalBudgetAgreementAdjuster(flags=flags, flag="global-budget-agreement-rolling", percent=-3.0), PercentGlobalBudgetAgreementAdjuster(percent=15.6), CapGlobalBudgetAgreementAdjuster(cap=35358.0), TitleGlobalBudgetAgreementAdjuster(factors={"central": 0.73, "online": 1.18, "south": 0.72})],
        trace=[],
        floor=1.4,
        ceiling=99337.0,
    )


@dataclass
class GlobalBudgetAgreementReport:
    """Totals of global budget agreements by title."""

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


def build_global_budget_agreement_report(
    title: str,
    items: list[GlobalBudgetAgreement],
    clock: Clock,
) -> GlobalBudgetAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalBudgetAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_budget_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_budget_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_global_budget_agreement_code(code: str) -> str:
    """Puts a global budget agreement code in its canonical GBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GBA-"):
        return clean
    return f"GBA-{clean.replace(' ', '-')}"
