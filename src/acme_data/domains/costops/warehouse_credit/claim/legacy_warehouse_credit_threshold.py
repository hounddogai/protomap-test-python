"""Legacy warehouse credit thresholds: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.batch.budget_group import budget_group_bucket
from acme_data.domains.costops.budget.batch.legacy_budget_entry import LegacyBudgetEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyWarehouseCreditThresholdStatus(StrEnum):
    """Where a legacy warehouse credit threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyWarehouseCreditThreshold:
    """A legacy warehouse credit threshold as the warehouse credit team keeps it."""

    code: str
    title: str
    pinned: bool
    job_id: str
    visible: bool
    region: str
    channel: str
    rate: float
    source: str
    owner_id: str
    status: LegacyWarehouseCreditThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditThresholdStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditThresholdStatus.IDLE:
                match next_:
                    case LegacyWarehouseCreditThresholdStatus.READY | LegacyWarehouseCreditThresholdStatus.DRAINING:
                        return True
                return False
            case LegacyWarehouseCreditThresholdStatus.WARMING:
                match next_:
                    case LegacyWarehouseCreditThresholdStatus.STOPPED:
                        return True
                return False
            case LegacyWarehouseCreditThresholdStatus.READY:
                return next_ == LegacyWarehouseCreditThresholdStatus.STOPPED
            case LegacyWarehouseCreditThresholdStatus.DRAINING:
                match next_:
                    case LegacyWarehouseCreditThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyWarehouseCreditThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy warehouse credit threshold'} {self.code}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> LegacyWarehouseCreditThreshold:
        return LegacyWarehouseCreditThreshold(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            job_id=self.job_id,
            visible=self.visible,
            region=self.region,
            channel=self.channel,
            rate=self.rate,
            source=self.source,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_warehouse_credit_threshold(code: str, title: str) -> LegacyWarehouseCreditThreshold:
    """Starts a legacy warehouse credit threshold in status idle."""
    return LegacyWarehouseCreditThreshold(
        code=code,
        title=title,
        pinned=False,
        job_id="",
        visible=False,
        region="",
        channel="",
        rate=0.0,
        source="",
        owner_id="",
        status=LegacyWarehouseCreditThresholdStatus.IDLE,
    )


class LegacyWarehouseCreditThresholdRule(Protocol):
    """A rule a legacy warehouse credit threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditThresholdTitleLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditThresholdRequiredCodeRule:
    message: str

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditThresholdRequiredJobIdRule:
    message: str

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyWarehouseCreditThresholdRequiredRegionRule:
    message: str

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditThresholdRateRangeRule:
    min: float
    max: float

    def check(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class LegacyWarehouseCreditThresholdValidator:
    """Runs every rule of a legacy warehouse credit threshold."""

    rules: list[LegacyWarehouseCreditThresholdRule]

    def validate(self, item: LegacyWarehouseCreditThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyWarehouseCreditThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_threshold_validator() -> LegacyWarehouseCreditThresholdValidator:
    return LegacyWarehouseCreditThresholdValidator(
        rules=[LegacyWarehouseCreditThresholdTitleLengthRule(max_length=86400), LegacyWarehouseCreditThresholdRequiredCodeRule(message="legacy warehouse credit threshold needs a value"), LegacyWarehouseCreditThresholdRequiredJobIdRule(message="legacy warehouse credit threshold needs an entry"), LegacyWarehouseCreditThresholdCodePrefixRule(prefix="REF"), LegacyWarehouseCreditThresholdRequiredRegionRule(message="legacy warehouse credit threshold needs an entry"), LegacyWarehouseCreditThresholdRateRangeRule(min=1.0, max=2851.5)],
    )


class LegacyWarehouseCreditThresholdStore(Protocol):
    """Keeps legacy warehouse credit thresholds by code."""

    def find(self, code: str) -> LegacyWarehouseCreditThreshold | None: ...

    def save(self, item: LegacyWarehouseCreditThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditThreshold]: ...


@dataclass
class MemoryLegacyWarehouseCreditThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditThreshold]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditThreshold) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditThreshold]:
        out: list[LegacyWarehouseCreditThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_threshold_store() -> LegacyWarehouseCreditThresholdStore:
    return MemoryLegacyWarehouseCreditThresholdStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditThresholdStore
    entries: dict[str, LegacyWarehouseCreditThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditThreshold]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_threshold_store(
    inner: MemoryLegacyWarehouseCreditThresholdStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditThresholdStore:
    return CachedLegacyWarehouseCreditThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditThresholdQuery:
    """Selects legacy warehouse credit thresholds. Empty fields match all."""

    region: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditThreshold]) -> list[LegacyWarehouseCreditThreshold]:
        matched: list[LegacyWarehouseCreditThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_thresholds(
    store: LegacyWarehouseCreditThresholdStore,
    query: LegacyWarehouseCreditThresholdQuery,
) -> list[LegacyWarehouseCreditThreshold]:
    return query.apply(store.list())


@dataclass
class LegacyWarehouseCreditThresholdView:
    """How screens and exports show a legacy warehouse credit threshold."""

    code_text: str
    title: str
    pinned_text: str
    job_id_text: str
    visible: str
    region: str
    channel_text: str
    rate: str
    source: str
    owner_id: str
    status_label: str


def to_legacy_warehouse_credit_threshold_view(
    item: LegacyWarehouseCreditThreshold,
) -> LegacyWarehouseCreditThresholdView:
    return LegacyWarehouseCreditThresholdView(
        code_text=item.code,
        title=item.title,
        pinned_text=f"{item.pinned}",
        job_id_text=item.job_id,
        visible=f"{item.visible}",
        region=item.region,
        channel_text=item.channel,
        rate=format(item.rate, ".2f"),
        source=truncate(item.source, 80),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_warehouse_credit_threshold_views(
    items: list[LegacyWarehouseCreditThreshold],
) -> list[LegacyWarehouseCreditThresholdView]:
    views: list[LegacyWarehouseCreditThresholdView] = []
    for item in items:
        views.append(to_legacy_warehouse_credit_threshold_view(item))
    return views


def sum_legacy_warehouse_credit_threshold_view(view: LegacyWarehouseCreditThresholdView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class LegacyWarehouseCreditThresholdReport:
    """Totals of legacy warehouse credit thresholds by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_legacy_warehouse_credit_threshold_report(
    title: str,
    items: list[LegacyWarehouseCreditThreshold],
    clock: Clock,
) -> LegacyWarehouseCreditThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyWarehouseCreditThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_warehouse_credit_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_warehouse_credit_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-warehouse-credit-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_warehouse_credit_threshold_code(code: str) -> str:
    """Puts a legacy warehouse credit threshold code in its canonical LWCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LWCT-"):
        return clean
    return f"LWCT-{clean.replace(' ', '-')}"


def legacy_warehouse_credit_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11553.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11553.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_budget_entries_for_threshold(items: list[LegacyBudgetEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_legacy_warehouse_credit_thresholds_from_entry(
    items: list[LegacyBudgetEntry],
) -> list[LegacyWarehouseCreditThreshold]:
    out: list[LegacyWarehouseCreditThreshold] = []
    for item in items:
        derived = new_legacy_warehouse_credit_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_legacy_warehouse_credit_threshold(item: LegacyWarehouseCreditThreshold) -> str:
    return budget_group_bucket(item.measured_value())
