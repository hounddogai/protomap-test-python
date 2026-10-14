"""Storage tier rules: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.summary.budget_summary import BudgetSummary
from acme_data.domains.costops.budget.summary.lenient_budget_rule import lenient_budget_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierRuleStatus(StrEnum):
    """Where a storage tier rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierRule:
    """A storage tier rule as the storage tier team keeps it."""

    code: str
    label: str
    watermark: int
    revision: int
    weight: float
    model_id: str
    minimum: float
    batch_size: int
    currency: str
    status: StorageTierRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierRuleStatus) -> bool:
        match self.status:
            case StorageTierRuleStatus.NEW:
                match next_:
                    case StorageTierRuleStatus.DONE:
                        return True
                return False
            case StorageTierRuleStatus.QUEUED:
                match next_:
                    case StorageTierRuleStatus.RUNNING | StorageTierRuleStatus.FAILED:
                        return True
                return False
            case StorageTierRuleStatus.RUNNING:
                return next_ == StorageTierRuleStatus.DONE or next_ == StorageTierRuleStatus.FAILED
            case StorageTierRuleStatus.DONE:
                return next_ == StorageTierRuleStatus.FAILED
        return False

    def move_to(self, next_: StorageTierRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(float(self.revision) - float(self.batch_size), 2)

    def copy(self) -> StorageTierRule:
        return StorageTierRule(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            revision=self.revision,
            weight=self.weight,
            model_id=self.model_id,
            minimum=self.minimum,
            batch_size=self.batch_size,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_rule(code: str, label: str) -> StorageTierRule:
    """Starts a storage tier rule in status new."""
    return StorageTierRule(
        code=code,
        label=label,
        watermark=0,
        revision=0,
        weight=0.0,
        model_id="",
        minimum=0.0,
        batch_size=0,
        currency="",
        status=StorageTierRuleStatus.NEW,
    )


class StorageTierRuleRule(Protocol):
    """A rule a storage tier rule must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierRule) -> list[str]: ...


@dataclass
class StorageTierRuleModelIdLengthRule:
    max_length: int

    def check(self, item: StorageTierRule) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierRuleRequiredLabelRule:
    message: str

    def check(self, item: StorageTierRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierRuleCurrencyLengthRule:
    max_length: int

    def check(self, item: StorageTierRule) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierRuleCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierRuleRequiredCurrencyRule:
    message: str

    def check(self, item: StorageTierRule) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierRuleRequiredModelIdRule:
    message: str

    def check(self, item: StorageTierRule) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierRuleValidator:
    """Runs every rule of a storage tier rule."""

    rules: list[StorageTierRuleRule]

    def validate(self, item: StorageTierRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_rule_validator() -> StorageTierRuleValidator:
    return StorageTierRuleValidator(
        rules=[StorageTierRuleModelIdLengthRule(max_length=80), StorageTierRuleRequiredLabelRule(message="storage tier rule needs an entry"), StorageTierRuleCurrencyLengthRule(max_length=3600), StorageTierRuleCodeLengthRule(max_length=80), StorageTierRuleRequiredCurrencyRule(message="storage tier rule needs this field"), StorageTierRuleRequiredModelIdRule(message="storage tier rule needs a value")],
    )


class StorageTierRuleStore(Protocol):
    """Keeps storage tier rules by code."""

    def find(self, code: str) -> StorageTierRule | None: ...

    def save(self, item: StorageTierRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierRule]: ...


@dataclass
class MemoryStorageTierRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierRule]
    order: list[str]

    def find(self, code: str) -> StorageTierRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierRule) -> None:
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

    def list(self) -> list[StorageTierRule]:
        out: list[StorageTierRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_rule_store() -> StorageTierRuleStore:
    return MemoryStorageTierRuleStore(items={}, order=[])


@dataclass
class CachedStorageTierRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierRuleStore
    entries: dict[str, StorageTierRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierRule]:
        return self.inner.list()


def new_cached_storage_tier_rule_store(
    inner: MemoryStorageTierRuleStore,
    ttl: int,
    clock: Clock,
) -> StorageTierRuleStore:
    return CachedStorageTierRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierRuleQuery:
    """Selects storage tier rules. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierRule]) -> list[StorageTierRule]:
        matched: list[StorageTierRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_rules(store: StorageTierRuleStore, query: StorageTierRuleQuery) -> list[StorageTierRule]:
    return query.apply(store.list())


class StorageTierRuleAdjuster(Protocol):
    """One step of the storage tier rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierRule, value: float) -> float: ...


@dataclass
class PercentStorageTierRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStorageTierRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelStorageTierRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StorageTierRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStorageTierRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierRuleEngine:
    """Runs the storage tier rule steps in order and keeps a trace of each."""

    steps: list[StorageTierRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierRule) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[StorageTierRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_rule_engine(flags: Registry) -> StorageTierRuleEngine:
    return StorageTierRuleEngine(
        steps=[PercentStorageTierRuleAdjuster(percent=16.3), FlaggedStorageTierRuleAdjuster(flags=flags, flag="storage-tier-rule-rolling", percent=-2.6), TieredStorageTierRuleAdjuster(bounds=[3003.0, 6001.0, 9759.0], rates=[1.12, 0.84, 1.13]), LabelStorageTierRuleAdjuster(factors={"north": 1.31}), CapStorageTierRuleAdjuster(cap=23706.0)],
        trace=[],
        floor=2.4,
        ceiling=5583.5,
    )


@dataclass
class StorageTierRuleView:
    """How screens and exports show a storage tier rule."""

    code: str
    label_text: str
    watermark: str
    revision_text: str
    weight: str
    model_id_text: str
    minimum: str
    batch_size: str
    currency: str
    status_label: str


def to_storage_tier_rule_view(item: StorageTierRule) -> StorageTierRuleView:
    return StorageTierRuleView(
        code=truncate(item.code, 40),
        label_text=item.label,
        watermark=str(item.watermark),
        revision_text=str(item.revision),
        weight=format(item.weight, ".2f"),
        model_id_text=item.model_id,
        minimum=format(item.minimum, ".2f"),
        batch_size=str(item.batch_size),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_rule_views(items: list[StorageTierRule]) -> list[StorageTierRuleView]:
    views: list[StorageTierRuleView] = []
    for item in items:
        views.append(to_storage_tier_rule_view(item))
    return views


def sum_storage_tier_rule_view(view: StorageTierRuleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_revision = int(view.revision_text)
    parsed_weight = float(view.weight)
    return float(parsed_watermark) + float(parsed_revision) + parsed_weight


@dataclass
class StorageTierRuleReport:
    """Totals of storage tier rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_storage_tier_rule_report(title: str, items: list[StorageTierRule], clock: Clock) -> StorageTierRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_rule_code(code: str) -> str:
    """Puts a storage tier rule code in its canonical STR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STR-"):
        return clean
    return f"STR-{clean.replace(' ', '-')}"


def probe_storage_tier_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def storage_tier_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67921.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67921.0:
            break
        spent += amount
        accepted += 1
    return accepted


def storage_tier_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_budget_summaries_for_rule(items: list[BudgetSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_storage_tier_rules_from_summary(items: list[BudgetSummary]) -> list[StorageTierRule]:
    out: list[StorageTierRule] = []
    for item in items:
        derived = new_storage_tier_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_storage_tier_rule(item: StorageTierRule) -> float:
    return lenient_budget_rule_weight(3, True)
