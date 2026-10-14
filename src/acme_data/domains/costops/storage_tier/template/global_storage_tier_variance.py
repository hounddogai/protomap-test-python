"""Global storage tier variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalStorageTierVarianceStatus(StrEnum):
    """Where a global storage tier variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalStorageTierVariance:
    """One global storage tier variance, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    updated_at: int
    contact_email: str
    status: GlobalStorageTierVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStorageTierVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalStorageTierVarianceStatus) -> bool:
        match self.status:
            case GlobalStorageTierVarianceStatus.PROPOSED:
                return next_ == GlobalStorageTierVarianceStatus.APPROVED
            case GlobalStorageTierVarianceStatus.APPROVED:
                return next_ == GlobalStorageTierVarianceStatus.REJECTED or next_ == GlobalStorageTierVarianceStatus.WITHDRAWN
            case GlobalStorageTierVarianceStatus.REJECTED:
                match next_:
                    case GlobalStorageTierVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalStorageTierVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global storage tier variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> GlobalStorageTierVariance:
        return GlobalStorageTierVariance(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_storage_tier_variance(code: str, title: str) -> GlobalStorageTierVariance:
    """Starts a global storage tier variance in status proposed."""
    return GlobalStorageTierVariance(
        code=code,
        title=title,
        job_id="",
        updated_at=0,
        contact_email="",
        status=GlobalStorageTierVarianceStatus.PROPOSED,
    )


class GlobalStorageTierVarianceRule(Protocol):
    """A rule a global storage tier variance must pass. Check returns its problems, or none."""

    def check(self, item: GlobalStorageTierVariance) -> list[str]: ...


@dataclass
class GlobalStorageTierVarianceCodePrefixRule:
    prefix: str

    def check(self, item: GlobalStorageTierVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalStorageTierVarianceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalStorageTierVariance) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalStorageTierVarianceContactEmailLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierVariance) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierVarianceRequiredJobIdRule:
    message: str

    def check(self, item: GlobalStorageTierVariance) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierVarianceRequiredTitleRule:
    message: str

    def check(self, item: GlobalStorageTierVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierVarianceAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: GlobalStorageTierVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class GlobalStorageTierVarianceValidator:
    """Runs every rule of a global storage tier variance."""

    rules: list[GlobalStorageTierVarianceRule]

    def validate(self, item: GlobalStorageTierVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalStorageTierVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalStorageTierVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_storage_tier_variance_validator() -> GlobalStorageTierVarianceValidator:
    return GlobalStorageTierVarianceValidator(
        rules=[GlobalStorageTierVarianceCodePrefixRule(prefix="Q"), GlobalStorageTierVarianceUpdatedAtRangeRule(min=1000, max=1000), GlobalStorageTierVarianceContactEmailLengthRule(max_length=1000), GlobalStorageTierVarianceRequiredJobIdRule(message="global storage tier variance needs this field"), GlobalStorageTierVarianceRequiredTitleRule(message="global storage tier variance needs an entry"), GlobalStorageTierVarianceAllowedContactEmailRule(allowed=["regional", "global"])],
    )


class GlobalStorageTierVarianceStore(Protocol):
    """Keeps global storage tier variances by code."""

    def find(self, code: str) -> GlobalStorageTierVariance | None: ...

    def save(self, item: GlobalStorageTierVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalStorageTierVariance]: ...


@dataclass
class MemoryGlobalStorageTierVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalStorageTierVariance]
    order: list[str]

    def find(self, code: str) -> GlobalStorageTierVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalStorageTierVariance) -> None:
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

    def list(self) -> list[GlobalStorageTierVariance]:
        out: list[GlobalStorageTierVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_storage_tier_variance_store() -> GlobalStorageTierVarianceStore:
    return MemoryGlobalStorageTierVarianceStore(items={}, order=[])


@dataclass
class CachedGlobalStorageTierVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalStorageTierVarianceStore
    entries: dict[str, GlobalStorageTierVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalStorageTierVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalStorageTierVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalStorageTierVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalStorageTierVariance]:
        return self.inner.list()


def new_cached_global_storage_tier_variance_store(
    inner: MemoryGlobalStorageTierVarianceStore,
    ttl: int,
    clock: Clock,
) -> GlobalStorageTierVarianceStore:
    return CachedGlobalStorageTierVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalStorageTierVarianceQuery:
    """Selects global storage tier variances. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalStorageTierVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalStorageTierVariance]) -> list[GlobalStorageTierVariance]:
        matched: list[GlobalStorageTierVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_storage_tier_variances(
    store: GlobalStorageTierVarianceStore,
    query: GlobalStorageTierVarianceQuery,
) -> list[GlobalStorageTierVariance]:
    return query.apply(store.list())


class GlobalStorageTierVarianceModifier(Protocol):
    """One step of the global storage tier variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float: ...


@dataclass
class PercentGlobalStorageTierVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGlobalStorageTierVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalStorageTierVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalStorageTierVarianceUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapGlobalStorageTierVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalStorageTierVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalStorageTierVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalStorageTierVarianceEngine:
    """Runs the global storage tier variance steps in order and keeps a trace of each."""

    steps: list[GlobalStorageTierVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalStorageTierVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalStorageTierVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_storage_tier_variance_engine() -> GlobalStorageTierVarianceEngine:
    return GlobalStorageTierVarianceEngine(
        steps=[PercentGlobalStorageTierVarianceAdjuster(percent=7.1), TitleGlobalStorageTierVarianceAdjuster(factors={"retail": 1.07, "west": 0.74, "south": 1.02}), TieredGlobalStorageTierVarianceAdjuster(bounds=[1394.0, 5434.0, 8164.0, 8975.0], rates=[0.83, 0.87, 1.2, 0.97]), GlobalStorageTierVarianceUpdatedAtOffsetAdjuster(weight=0.06), CapGlobalStorageTierVarianceAdjuster(cap=38309.0), RoundingGlobalStorageTierVarianceAdjuster(step=0.1)],
        trace=[],
        floor=0.3,
        ceiling=61300.7,
    )


@dataclass
class GlobalStorageTierVarianceView:
    """How screens and exports show a global storage tier variance."""

    code: str
    title_text: str
    job_id_text: str
    updated_at_text: str
    contact_email_text: str
    status_label: str


def to_global_storage_tier_variance_view(item: GlobalStorageTierVariance) -> GlobalStorageTierVarianceView:
    return GlobalStorageTierVarianceView(
        code=item.code,
        title_text=truncate(item.title, 120),
        job_id_text=item.job_id,
        updated_at_text=str(item.updated_at),
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_global_storage_tier_variance_views(
    items: list[GlobalStorageTierVariance],
) -> list[GlobalStorageTierVarianceView]:
    views: list[GlobalStorageTierVarianceView] = []
    for item in items:
        views.append(to_global_storage_tier_variance_view(item))
    return views


def sum_global_storage_tier_variance_view(view: GlobalStorageTierVarianceView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_updated_at)


@dataclass
class GlobalStorageTierVarianceReport:
    """Totals of global storage tier variances by title."""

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


def build_global_storage_tier_variance_report(
    title: str,
    items: list[GlobalStorageTierVariance],
    clock: Clock,
) -> GlobalStorageTierVarianceReport:
    groups: dict[str, list[GlobalStorageTierVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalStorageTierVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlobalStorageTierVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalStorageTierVarianceService:
    """Moves global storage tier variances through their life cycle and keeps a journal of what it did."""

    store: GlobalStorageTierVarianceStore
    validator: GlobalStorageTierVarianceValidator
    clock: Clock
    journal: list[str]
    engine: GlobalStorageTierVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalStorageTierVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalStorageTierVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier variance {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_storage_tier_variance_service(
    store: GlobalStorageTierVarianceStore,
    clock: Clock,
) -> GlobalStorageTierVarianceService:
    return GlobalStorageTierVarianceService(
        store=store,
        validator=default_global_storage_tier_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_global_storage_tier_variance_engine(),
    )


def probe_global_storage_tier_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-storage-tier-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def global_storage_tier_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
