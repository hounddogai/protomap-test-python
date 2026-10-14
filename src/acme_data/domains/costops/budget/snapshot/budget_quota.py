"""Budget quotas: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.quota.chargeback_manifest import (
    ChargebackManifest,
    classify_chargeback_manifest,
)
from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_rollup import (
    WarehouseCreditRollup,
    classify_warehouse_credit_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetQuotaStatus(StrEnum):
    """Where a budget quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetQuota:
    """One budget quota, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    schema_version: int
    label: str
    contact_email: str
    status: BudgetQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetQuotaStatus) -> bool:
        match self.status:
            case BudgetQuotaStatus.PROPOSED:
                return next_ == BudgetQuotaStatus.APPROVED or next_ == BudgetQuotaStatus.WITHDRAWN
            case BudgetQuotaStatus.APPROVED:
                return next_ == BudgetQuotaStatus.REJECTED
            case BudgetQuotaStatus.REJECTED:
                match next_:
                    case BudgetQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'budget quota'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.accuracy + float(self.schema_version), 2)

    def copy(self) -> BudgetQuota:
        return BudgetQuota(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            label=self.label,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_quota(code: str, name: str) -> BudgetQuota:
    """Starts a budget quota in status proposed."""
    return BudgetQuota(
        code=code,
        name=name,
        accuracy=0.0,
        schema_version=0,
        label="",
        contact_email="",
        status=BudgetQuotaStatus.PROPOSED,
    )


class BudgetQuotaRule(Protocol):
    """A rule a budget quota must pass. Check returns its problems, or none."""

    def check(self, item: BudgetQuota) -> list[str]: ...


@dataclass
class BudgetQuotaAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: BudgetQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is below minimum"]
        return []


@dataclass
class BudgetQuotaCodePrefixRule:
    prefix: str

    def check(self, item: BudgetQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetQuotaSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BudgetQuota) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetQuotaContactEmailLengthRule:
    max_length: int

    def check(self, item: BudgetQuota) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetQuotaLabelLengthRule:
    max_length: int

    def check(self, item: BudgetQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetQuotaValidator:
    """Runs every rule of a budget quota."""

    rules: list[BudgetQuotaRule]

    def validate(self, item: BudgetQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_quota_validator() -> BudgetQuotaValidator:
    return BudgetQuotaValidator(
        rules=[BudgetQuotaAllowedContactEmailRule(allowed=[]), BudgetQuotaCodePrefixRule(prefix="Q"), BudgetQuotaSchemaVersionRangeRule(min=80, max=80), BudgetQuotaContactEmailLengthRule(max_length=86400), BudgetQuotaLabelLengthRule(max_length=86400)],
    )


class BudgetQuotaStore(Protocol):
    """Keeps budget quotas by code."""

    def find(self, code: str) -> BudgetQuota | None: ...

    def save(self, item: BudgetQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetQuota]: ...


@dataclass
class MemoryBudgetQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetQuota]
    order: list[str]

    def find(self, code: str) -> BudgetQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetQuota) -> None:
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

    def list(self) -> list[BudgetQuota]:
        out: list[BudgetQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_quota_store() -> BudgetQuotaStore:
    return MemoryBudgetQuotaStore(items={}, order=[])


@dataclass
class CachedBudgetQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetQuotaStore
    entries: dict[str, BudgetQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetQuota]:
        return self.inner.list()


def new_cached_budget_quota_store(inner: MemoryBudgetQuotaStore, ttl: int, clock: Clock) -> BudgetQuotaStore:
    return CachedBudgetQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetQuotaQuery:
    """Selects budget quotas. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetQuota]) -> list[BudgetQuota]:
        matched: list[BudgetQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_quotas(store: BudgetQuotaStore, query: BudgetQuotaQuery) -> list[BudgetQuota]:
    return query.apply(store.list())


class BudgetQuotaAdjuster(Protocol):
    """One step of the budget quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetQuota, value: float) -> float: ...


@dataclass
class TieredBudgetQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBudgetQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBudgetQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BudgetQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumBudgetQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BudgetQuotaSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: BudgetQuota, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class BudgetQuotaEngine:
    """Runs the budget quota steps in order and keeps a trace of each."""

    steps: list[BudgetQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetQuota) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[BudgetQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_quota_engine() -> BudgetQuotaEngine:
    return BudgetQuotaEngine(
        steps=[TieredBudgetQuotaAdjuster(bounds=[278.0, 4303.0], rates=[0.94, 0.83]), PercentBudgetQuotaAdjuster(percent=-5.4), NameBudgetQuotaAdjuster(factors={"online": 0.88}), MinimumBudgetQuotaAdjuster(minimum=3.6), BudgetQuotaSchemaVersionOffsetAdjuster(weight=1.77)],
        trace=[],
        floor=1.7,
        ceiling=68887.7,
    )


@dataclass
class BudgetQuotaView:
    """How screens and exports show a budget quota."""

    code_text: str
    name: str
    accuracy: str
    schema_version: str
    label: str
    contact_email_text: str
    status_label: str


def to_budget_quota_view(item: BudgetQuota) -> BudgetQuotaView:
    return BudgetQuotaView(
        code_text=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        schema_version=str(item.schema_version),
        label=item.label,
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_budget_quota_views(items: list[BudgetQuota]) -> list[BudgetQuotaView]:
    views: list[BudgetQuotaView] = []
    for item in items:
        views.append(to_budget_quota_view(item))
    return views


def sum_budget_quota_view(view: BudgetQuotaView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_schema_version = int(view.schema_version)
    return parsed_accuracy + float(parsed_schema_version)


@dataclass
class BudgetQuotaReport:
    """Totals of budget quotas by name."""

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


def build_budget_quota_report(title: str, items: list[BudgetQuota], clock: Clock) -> BudgetQuotaReport:
    groups: dict[str, list[BudgetQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return BudgetQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_budget_quota(score: float) -> str:
    """Names the band a budget quota score falls in."""
    if score < 32.4:
        return "high"
    if score < 50.2:
        return "elevated"
    if score < 67.1:
        return "ok"
    return "watch"


def normalize_budget_quota_code(code: str) -> str:
    """Puts a budget quota code in its canonical BQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BQ-"):
        return clean
    return f"BQ-{clean.replace(' ', '-')}"


def budget_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_budget_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_chargeback_manifests_for_quota(items: list[ChargebackManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_budget_quotas_from_manifest(items: list[ChargebackManifest]) -> list[BudgetQuota]:
    out: list[BudgetQuota] = []
    for item in items:
        derived = new_budget_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_budget_quota(item: BudgetQuota) -> str:
    return classify_chargeback_manifest(item.weighted_total())


def summarize_warehouse_credit_rollups_for_quota(items: list[WarehouseCreditRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_budget_quotas_from_rollup(items: list[WarehouseCreditRollup]) -> list[BudgetQuota]:
    out: list[BudgetQuota] = []
    for item in items:
        derived = new_budget_quota(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_budget_quota(item: BudgetQuota) -> str:
    return classify_warehouse_credit_rollup(item.weighted_total())
