"""Tiered cursor quotas: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_score.batched_sync_run_score import (
    normalize_batched_sync_run_score_code,
)
from acme_data.domains.ingestion.sync_run.run_score.sync_run_exception import SyncRunException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCursorQuotaStatus(StrEnum):
    """Where a tiered cursor quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredCursorQuota:
    """One tiered cursor quota, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    floor_value: float
    currency: str
    owner_team: str
    row_count: int
    status: TieredCursorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCursorQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredCursorQuotaStatus) -> bool:
        match self.status:
            case TieredCursorQuotaStatus.IDLE:
                match next_:
                    case TieredCursorQuotaStatus.STOPPED:
                        return True
                return False
            case TieredCursorQuotaStatus.WARMING:
                match next_:
                    case TieredCursorQuotaStatus.DRAINING | TieredCursorQuotaStatus.STOPPED:
                        return True
                return False
            case TieredCursorQuotaStatus.READY:
                match next_:
                    case TieredCursorQuotaStatus.STOPPED:
                        return True
                return False
            case TieredCursorQuotaStatus.DRAINING:
                return next_ == TieredCursorQuotaStatus.STOPPED
        return False

    def move_to(self, next_: TieredCursorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cursor quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.floor_value + float(self.row_count), 2)

    def copy(self) -> TieredCursorQuota:
        return TieredCursorQuota(
            code=self.code,
            label=self.label,
            column=self.column,
            floor_value=self.floor_value,
            currency=self.currency,
            owner_team=self.owner_team,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_cursor_quota(code: str, label: str) -> TieredCursorQuota:
    """Starts a tiered cursor quota in status idle."""
    return TieredCursorQuota(
        code=code,
        label=label,
        column="",
        floor_value=0.0,
        currency="",
        owner_team="",
        row_count=0,
        status=TieredCursorQuotaStatus.IDLE,
    )


class TieredCursorQuotaRule(Protocol):
    """A rule a tiered cursor quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredCursorQuota) -> list[str]: ...


@dataclass
class TieredCursorQuotaRequiredCurrencyRule:
    message: str

    def check(self, item: TieredCursorQuota) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCursorQuotaCodeLengthRule:
    max_length: int

    def check(self, item: TieredCursorQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCursorQuotaRequiredColumnRule:
    message: str

    def check(self, item: TieredCursorQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCursorQuotaCurrencyLengthRule:
    max_length: int

    def check(self, item: TieredCursorQuota) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCursorQuotaValidator:
    """Runs every rule of a tiered cursor quota."""

    rules: list[TieredCursorQuotaRule]

    def validate(self, item: TieredCursorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredCursorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCursorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cursor_quota_validator() -> TieredCursorQuotaValidator:
    return TieredCursorQuotaValidator(
        rules=[TieredCursorQuotaRequiredCurrencyRule(message="tiered cursor quota needs a value"), TieredCursorQuotaCodeLengthRule(max_length=3600), TieredCursorQuotaRequiredColumnRule(message="tiered cursor quota needs this field"), TieredCursorQuotaCurrencyLengthRule(max_length=1000)],
    )


class TieredCursorQuotaStore(Protocol):
    """Keeps tiered cursor quotas by code."""

    def find(self, code: str) -> TieredCursorQuota | None: ...

    def save(self, item: TieredCursorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCursorQuota]: ...


@dataclass
class MemoryTieredCursorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCursorQuota]
    order: list[str]

    def find(self, code: str) -> TieredCursorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCursorQuota) -> None:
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

    def list(self) -> list[TieredCursorQuota]:
        out: list[TieredCursorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cursor_quota_store() -> TieredCursorQuotaStore:
    return MemoryTieredCursorQuotaStore(items={}, order=[])


@dataclass
class CachedTieredCursorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCursorQuotaStore
    entries: dict[str, TieredCursorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCursorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCursorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCursorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCursorQuota]:
        return self.inner.list()


def new_cached_tiered_cursor_quota_store(
    inner: MemoryTieredCursorQuotaStore,
    ttl: int,
    clock: Clock,
) -> TieredCursorQuotaStore:
    return CachedTieredCursorQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredCursorQuotaQuery:
    """Selects tiered cursor quotas. Empty fields match all."""

    owner_team: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCursorQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCursorQuota]) -> list[TieredCursorQuota]:
        matched: list[TieredCursorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cursor_quotas(
    store: TieredCursorQuotaStore,
    query: TieredCursorQuotaQuery,
) -> list[TieredCursorQuota]:
    return query.apply(store.list())


class TieredCursorQuotaAdjuster(Protocol):
    """One step of the tiered cursor quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCursorQuota, value: float) -> float: ...


@dataclass
class TieredTieredCursorQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCursorQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTieredCursorQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredCursorQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamTieredCursorQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredCursorQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredCursorQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCursorQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCursorQuotaRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: TieredCursorQuota, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingTieredCursorQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCursorQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCursorQuotaEngine:
    """Runs the tiered cursor quota steps in order and keeps a trace of each."""

    steps: list[TieredCursorQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredCursorQuota) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCursorQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_cursor_quota_engine() -> TieredCursorQuotaEngine:
    return TieredCursorQuotaEngine(
        steps=[TieredTieredCursorQuotaAdjuster(bounds=[2568.0, 8499.0, 8968.0], rates=[0.96, 1.11, 1.13]), MinimumTieredCursorQuotaAdjuster(minimum=20.4), OwnerTeamTieredCursorQuotaAdjuster(factors={"north": 1.28, "central": 1.24}), CapTieredCursorQuotaAdjuster(cap=31537.0), TieredCursorQuotaRowCountOffsetAdjuster(weight=1.42), RoundingTieredCursorQuotaAdjuster(step=0.05)],
        trace=[],
        floor=1.6,
        ceiling=89970.7,
    )


@dataclass
class TieredCursorQuotaView:
    """How screens and exports show a tiered cursor quota."""

    code: str
    label: str
    column: str
    floor_value: str
    currency: str
    owner_team: str
    row_count: str
    status_label: str


def to_tiered_cursor_quota_view(item: TieredCursorQuota) -> TieredCursorQuotaView:
    return TieredCursorQuotaView(
        code=item.code,
        label=item.label,
        column=item.column,
        floor_value=format(item.floor_value, ".2f"),
        currency=item.currency,
        owner_team=item.owner_team,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cursor_quota_views(items: list[TieredCursorQuota]) -> list[TieredCursorQuotaView]:
    views: list[TieredCursorQuotaView] = []
    for item in items:
        views.append(to_tiered_cursor_quota_view(item))
    return views


def sum_tiered_cursor_quota_view(view: TieredCursorQuotaView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_row_count = int(view.row_count)
    return parsed_floor_value + float(parsed_row_count)


@dataclass
class TieredCursorQuotaReport:
    """Totals of tiered cursor quotas by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_tiered_cursor_quota_report(
    title: str,
    items: list[TieredCursorQuota],
    clock: Clock,
) -> TieredCursorQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredCursorQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_cursor_quota_code(code: str) -> str:
    """Puts a tiered cursor quota code in its canonical TCQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCQ-"):
        return clean
    return f"TCQ-{clean.replace(' ', '-')}"


def tiered_cursor_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_tiered_cursor_quota(score: float) -> str:
    """Names the band a tiered cursor quota score falls in."""
    if score < 10.5:
        return "medium"
    if score < 13.2:
        return "minimal"
    if score < 49.3:
        return "elevated"
    return "ok"


def probe_tiered_cursor_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-cursor-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_sync_run_exceptions_for_quota(items: list[SyncRunException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_cursor_quotas_from_exception(items: list[SyncRunException]) -> list[TieredCursorQuota]:
    out: list[TieredCursorQuota] = []
    for item in items:
        derived = new_tiered_cursor_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_tiered_cursor_quota(item: TieredCursorQuota) -> str:
    return normalize_batched_sync_run_score_code(item.code)
