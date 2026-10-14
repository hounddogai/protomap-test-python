"""Seasonal audit estimates: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.allocation.rolling_masking_rule_ledger import (
    classify_rolling_masking_rule_ledger,
)
from acme_data.domains.governance.masking_rule.allocation.seasonal_masking_rule_allocation import (
    SeasonalMaskingRuleAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalAuditEstimateStatus(StrEnum):
    """Where a seasonal audit estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalAuditEstimate:
    """A seasonal audit estimate. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    weight: float
    row_count: int
    channel: str
    contact_email: str
    grace_days: int
    created_at: int
    status: SeasonalAuditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAuditEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAuditEstimateStatus) -> bool:
        match self.status:
            case SeasonalAuditEstimateStatus.REQUESTED:
                return next_ == SeasonalAuditEstimateStatus.GRANTED or next_ == SeasonalAuditEstimateStatus.REVOKED
            case SeasonalAuditEstimateStatus.GRANTED:
                match next_:
                    case SeasonalAuditEstimateStatus.REVOKED | SeasonalAuditEstimateStatus.EXPIRED:
                        return True
                return False
            case SeasonalAuditEstimateStatus.REVOKED:
                match next_:
                    case SeasonalAuditEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAuditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal audit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal audit estimate'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.row_count) * self.weight, 2)

    def copy(self) -> SeasonalAuditEstimate:
        return SeasonalAuditEstimate(
            code=self.code,
            label=self.label,
            approved=self.approved,
            weight=self.weight,
            row_count=self.row_count,
            channel=self.channel,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_audit_estimate(code: str, label: str) -> SeasonalAuditEstimate:
    """Starts a seasonal audit estimate in status requested."""
    return SeasonalAuditEstimate(
        code=code,
        label=label,
        approved=False,
        weight=0.0,
        row_count=0,
        channel="",
        contact_email="",
        grace_days=0,
        created_at=0,
        status=SeasonalAuditEstimateStatus.REQUESTED,
    )


class SeasonalAuditEstimateRule(Protocol):
    """A rule a seasonal audit estimate must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAuditEstimate) -> list[str]: ...


@dataclass
class SeasonalAuditEstimateRequiredLabelRule:
    message: str

    def check(self, item: SeasonalAuditEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditEstimateLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditEstimateCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalAuditEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalAuditEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalAuditEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class SeasonalAuditEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalAuditEstimate) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalAuditEstimateCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditEstimateValidator:
    """Runs every rule of a seasonal audit estimate."""

    rules: list[SeasonalAuditEstimateRule]

    def validate(self, item: SeasonalAuditEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAuditEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAuditEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_audit_estimate_validator() -> SeasonalAuditEstimateValidator:
    return SeasonalAuditEstimateValidator(
        rules=[SeasonalAuditEstimateRequiredLabelRule(message="seasonal audit estimate needs an entry"), SeasonalAuditEstimateLabelLengthRule(max_length=1000), SeasonalAuditEstimateCodePrefixRule(prefix="ACM"), SeasonalAuditEstimateAllowedCodeRule(allowed=["adaptive", "global"]), SeasonalAuditEstimateCreatedAtRangeRule(min=64, max=64), SeasonalAuditEstimateCodeLengthRule(max_length=80)],
    )


class SeasonalAuditEstimateStore(Protocol):
    """Keeps seasonal audit estimates by code."""

    def find(self, code: str) -> SeasonalAuditEstimate | None: ...

    def save(self, item: SeasonalAuditEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAuditEstimate]: ...


@dataclass
class MemorySeasonalAuditEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAuditEstimate]
    order: list[str]

    def find(self, code: str) -> SeasonalAuditEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAuditEstimate) -> None:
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

    def list(self) -> list[SeasonalAuditEstimate]:
        out: list[SeasonalAuditEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_audit_estimate_store() -> SeasonalAuditEstimateStore:
    return MemorySeasonalAuditEstimateStore(items={}, order=[])


@dataclass
class CachedSeasonalAuditEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAuditEstimateStore
    entries: dict[str, SeasonalAuditEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAuditEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAuditEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAuditEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAuditEstimate]:
        return self.inner.list()


def new_cached_seasonal_audit_estimate_store(
    inner: MemorySeasonalAuditEstimateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAuditEstimateStore:
    return CachedSeasonalAuditEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAuditEstimateQuery:
    """Selects seasonal audit estimates. Empty fields match all."""

    channel: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAuditEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAuditEstimate]) -> list[SeasonalAuditEstimate]:
        matched: list[SeasonalAuditEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_audit_estimates(
    store: SeasonalAuditEstimateStore,
    query: SeasonalAuditEstimateQuery,
) -> list[SeasonalAuditEstimate]:
    return query.apply(store.list())


class SeasonalAuditEstimateFactor(Protocol):
    """One step of the seasonal audit estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAuditEstimate, value: float) -> float: ...


@dataclass
class TieredSeasonalAuditEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalAuditEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalAuditEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalAuditEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalAuditEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalAuditEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalAuditEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalAuditEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelSeasonalAuditEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalAuditEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalAuditEstimateEngine:
    """Runs the seasonal audit estimate steps in order and keeps a trace of each."""

    steps: list[SeasonalAuditEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalAuditEstimate) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalAuditEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_audit_estimate_engine(flags: Registry) -> SeasonalAuditEstimateEngine:
    return SeasonalAuditEstimateEngine(
        steps=[TieredSeasonalAuditEstimateAdjuster(bounds=[1733.0, 4665.0, 6732.0, 9219.0], rates=[1.11, 0.96, 1.01, 0.9]), RoundingSeasonalAuditEstimateAdjuster(step=0.05), CapSeasonalAuditEstimateAdjuster(cap=34610.0), FlaggedSeasonalAuditEstimateAdjuster(flags=flags, flag="seasonal-audit-estimate-pending", percent=5.9), ChannelSeasonalAuditEstimateAdjuster(factors={"north": 0.79})],
        trace=[],
        floor=2.9,
        ceiling=8081.0,
    )


@dataclass
class SeasonalAuditEstimateView:
    """How screens and exports show a seasonal audit estimate."""

    code: str
    label: str
    approved_text: str
    weight_text: str
    row_count: str
    channel: str
    contact_email_text: str
    grace_days_text: str
    created_at: str
    status_label: str


def to_seasonal_audit_estimate_view(item: SeasonalAuditEstimate) -> SeasonalAuditEstimateView:
    return SeasonalAuditEstimateView(
        code=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        weight_text=format(item.weight, ".2f"),
        row_count=str(item.row_count),
        channel=item.channel,
        contact_email_text=truncate(item.contact_email, 120),
        grace_days_text=str(item.grace_days),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_audit_estimate_views(items: list[SeasonalAuditEstimate]) -> list[SeasonalAuditEstimateView]:
    views: list[SeasonalAuditEstimateView] = []
    for item in items:
        views.append(to_seasonal_audit_estimate_view(item))
    return views


def sum_seasonal_audit_estimate_view(view: SeasonalAuditEstimateView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_row_count = int(view.row_count)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_weight + float(parsed_row_count) + float(parsed_grace_days)


@dataclass
class SeasonalAuditEstimateReport:
    """Totals of seasonal audit estimates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_audit_estimate_report(
    title: str,
    items: list[SeasonalAuditEstimate],
    clock: Clock,
) -> SeasonalAuditEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalAuditEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalAuditEstimateCoordinator:
    """Moves seasonal audit estimates through their life cycle and keeps a journal of what it did."""

    store: SeasonalAuditEstimateStore
    validator: SeasonalAuditEstimateValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalAuditEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal audit estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalAuditEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal audit estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalAuditEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal audit estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_audit_estimate_coordinator(
    store: SeasonalAuditEstimateStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalAuditEstimateCoordinator:
    return SeasonalAuditEstimateCoordinator(
        store=store,
        validator=default_seasonal_audit_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_audit_estimate_engine(flags),
    )


def normalize_seasonal_audit_estimate_code(code: str) -> str:
    """Puts a seasonal audit estimate code in its canonical SAE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAE-"):
        return clean
    return f"SAE-{clean.replace(' ', '-')}"


def classify_seasonal_audit_estimate(score: float) -> str:
    """Names the band a seasonal audit estimate score falls in."""
    if score < 34.0:
        return "high"
    if score < 85.0:
        return "watch"
    return "elevated"


def seasonal_audit_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68646.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68646.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_masking_rule_allocations_for_estimate(
    items: list[SeasonalMaskingRuleAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_seasonal_audit_estimates_from_allocation(
    items: list[SeasonalMaskingRuleAllocation],
) -> list[SeasonalAuditEstimate]:
    out: list[SeasonalAuditEstimate] = []
    for item in items:
        derived = new_seasonal_audit_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_seasonal_audit_estimate(item: SeasonalAuditEstimate) -> str:
    return classify_rolling_masking_rule_ledger(item.net_volume())
