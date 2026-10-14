"""Capped storage tier policies: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_summary.scheduled_chargeback_exception import (
    ScheduledChargebackException,
)
from acme_data.domains.costops.chargeback.chargeback_summary.tiered_chargeback_estimate import (
    normalize_tiered_chargeback_estimate_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedStorageTierPolicyStatus(StrEnum):
    """Where a capped storage tier policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedStorageTierPolicy:
    """The record of a capped storage tier policy and its current status."""

    code: str
    label: str
    retries: int
    row_count: int
    unit: str
    batch_size: int
    status: CappedStorageTierPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStorageTierPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedStorageTierPolicyStatus) -> bool:
        match self.status:
            case CappedStorageTierPolicyStatus.CREATED:
                return next_ == CappedStorageTierPolicyStatus.VALIDATED or next_ == CappedStorageTierPolicyStatus.PUBLISHED
            case CappedStorageTierPolicyStatus.VALIDATED:
                return next_ == CappedStorageTierPolicyStatus.PUBLISHED or next_ == CappedStorageTierPolicyStatus.RETIRED
            case CappedStorageTierPolicyStatus.PUBLISHED:
                match next_:
                    case CappedStorageTierPolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedStorageTierPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped storage tier policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.retries) * float(self.row_count), 2)

    def copy(self) -> CappedStorageTierPolicy:
        return CappedStorageTierPolicy(
            code=self.code,
            label=self.label,
            retries=self.retries,
            row_count=self.row_count,
            unit=self.unit,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_storage_tier_policy(code: str, label: str) -> CappedStorageTierPolicy:
    """Starts a capped storage tier policy in status created."""
    return CappedStorageTierPolicy(
        code=code,
        label=label,
        retries=0,
        row_count=0,
        unit="",
        batch_size=0,
        status=CappedStorageTierPolicyStatus.CREATED,
    )


class CappedStorageTierPolicyRule(Protocol):
    """A rule a capped storage tier policy must pass. Check returns its problems, or none."""

    def check(self, item: CappedStorageTierPolicy) -> list[str]: ...


@dataclass
class CappedStorageTierPolicyRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedStorageTierPolicy) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedStorageTierPolicyUnitLengthRule:
    max_length: int

    def check(self, item: CappedStorageTierPolicy) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStorageTierPolicyCodeLengthRule:
    max_length: int

    def check(self, item: CappedStorageTierPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStorageTierPolicyRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CappedStorageTierPolicy) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class CappedStorageTierPolicyRequiredLabelRule:
    message: str

    def check(self, item: CappedStorageTierPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierPolicyValidator:
    """Runs every rule of a capped storage tier policy."""

    rules: list[CappedStorageTierPolicyRule]

    def validate(self, item: CappedStorageTierPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedStorageTierPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStorageTierPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_storage_tier_policy_validator() -> CappedStorageTierPolicyValidator:
    return CappedStorageTierPolicyValidator(
        rules=[CappedStorageTierPolicyRetriesRangeRule(min=16, max=255), CappedStorageTierPolicyUnitLengthRule(max_length=32), CappedStorageTierPolicyCodeLengthRule(max_length=255), CappedStorageTierPolicyRowCountRangeRule(min=1000, max=3600), CappedStorageTierPolicyRequiredLabelRule(message="capped storage tier policy needs a value")],
    )


class CappedStorageTierPolicyStore(Protocol):
    """Keeps capped storage tier policies by code."""

    def find(self, code: str) -> CappedStorageTierPolicy | None: ...

    def save(self, item: CappedStorageTierPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStorageTierPolicy]: ...


@dataclass
class MemoryCappedStorageTierPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStorageTierPolicy]
    order: list[str]

    def find(self, code: str) -> CappedStorageTierPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStorageTierPolicy) -> None:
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

    def list(self) -> list[CappedStorageTierPolicy]:
        out: list[CappedStorageTierPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_storage_tier_policy_store() -> CappedStorageTierPolicyStore:
    return MemoryCappedStorageTierPolicyStore(items={}, order=[])


@dataclass
class CachedCappedStorageTierPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStorageTierPolicyStore
    entries: dict[str, CappedStorageTierPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStorageTierPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStorageTierPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStorageTierPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStorageTierPolicy]:
        return self.inner.list()


def new_cached_capped_storage_tier_policy_store(
    inner: MemoryCappedStorageTierPolicyStore,
    ttl: int,
    clock: Clock,
) -> CappedStorageTierPolicyStore:
    return CachedCappedStorageTierPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStorageTierPolicyQuery:
    """Selects capped storage tier policies. Empty fields match all."""

    unit: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStorageTierPolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStorageTierPolicy]) -> list[CappedStorageTierPolicy]:
        matched: list[CappedStorageTierPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_storage_tier_policies(
    store: CappedStorageTierPolicyStore,
    query: CappedStorageTierPolicyQuery,
) -> list[CappedStorageTierPolicy]:
    return query.apply(store.list())


class CappedStorageTierPolicyModifier(Protocol):
    """One step of the capped storage tier policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedStorageTierPolicy, value: float) -> float: ...


@dataclass
class CappedStorageTierPolicyBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: CappedStorageTierPolicy, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class RoundingCappedStorageTierPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedStorageTierPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedStorageTierPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedStorageTierPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedStorageTierPolicyEngine:
    """Runs the capped storage tier policy steps in order and keeps a trace of each."""

    steps: list[CappedStorageTierPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedStorageTierPolicy) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CappedStorageTierPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_storage_tier_policy_engine(flags: Registry) -> CappedStorageTierPolicyEngine:
    return CappedStorageTierPolicyEngine(
        steps=[CappedStorageTierPolicyBatchSizeOffsetAdjuster(weight=1.23), RoundingCappedStorageTierPolicyAdjuster(step=0.5), FlaggedCappedStorageTierPolicyAdjuster(flags=flags, flag="capped-storage-tier-policy-seasonal", percent=-0.2)],
        trace=[],
        floor=3.9,
        ceiling=62472.4,
    )


@dataclass
class CappedStorageTierPolicyView:
    """How screens and exports show a capped storage tier policy."""

    code: str
    label: str
    retries: str
    row_count_text: str
    unit: str
    batch_size: str
    status_label: str


def to_capped_storage_tier_policy_view(item: CappedStorageTierPolicy) -> CappedStorageTierPolicyView:
    return CappedStorageTierPolicyView(
        code=item.code,
        label=item.label,
        retries=str(item.retries),
        row_count_text=str(item.row_count),
        unit=truncate(item.unit, 80),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_capped_storage_tier_policy_views(items: list[CappedStorageTierPolicy]) -> list[CappedStorageTierPolicyView]:
    views: list[CappedStorageTierPolicyView] = []
    for item in items:
        views.append(to_capped_storage_tier_policy_view(item))
    return views


def sum_capped_storage_tier_policy_view(view: CappedStorageTierPolicyView) -> float:
    parsed_retries = int(view.retries)
    parsed_row_count = int(view.row_count_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_retries) + float(parsed_row_count) + float(parsed_batch_size)


@dataclass
class CappedStorageTierPolicyReport:
    """Totals of capped storage tier policies by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_storage_tier_policy_report(
    title: str,
    items: list[CappedStorageTierPolicy],
    clock: Clock,
) -> CappedStorageTierPolicyReport:
    groups: dict[str, list[CappedStorageTierPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedStorageTierPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return CappedStorageTierPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedStorageTierPolicyCoordinator:
    """Moves capped storage tier policies through their life cycle and keeps a journal of what it did."""

    store: CappedStorageTierPolicyStore
    validator: CappedStorageTierPolicyValidator
    clock: Clock
    journal: list[str]
    engine: CappedStorageTierPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped storage tier policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedStorageTierPolicyStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped storage tier policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedStorageTierPolicyStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped storage tier policy {code} not found")
        result = self.engine.compute(item)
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


def new_capped_storage_tier_policy_coordinator(
    store: CappedStorageTierPolicyStore,
    clock: Clock,
    flags: Registry,
) -> CappedStorageTierPolicyCoordinator:
    return CappedStorageTierPolicyCoordinator(
        store=store,
        validator=default_capped_storage_tier_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_storage_tier_policy_engine(flags),
    )


def probe_capped_storage_tier_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-storage-tier-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_storage_tier_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36804.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36804.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_storage_tier_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_capped_storage_tier_policy_code(code: str) -> str:
    """Puts a capped storage tier policy code in its canonical CSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSTP-"):
        return clean
    return f"CSTP-{clean.replace(' ', '-')}"


def summarize_scheduled_chargeback_exceptions_for_policy(
    items: list[ScheduledChargebackException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_capped_storage_tier_policies_from_exception(
    items: list[ScheduledChargebackException],
) -> list[CappedStorageTierPolicy]:
    out: list[CappedStorageTierPolicy] = []
    for item in items:
        derived = new_capped_storage_tier_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_capped_storage_tier_policy(item: CappedStorageTierPolicy) -> str:
    return normalize_tiered_chargeback_estimate_code(item.code)
