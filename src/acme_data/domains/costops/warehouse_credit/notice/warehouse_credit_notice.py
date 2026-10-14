"""Warehouse credit notices: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditNoticeStatus(StrEnum):
    """Where a warehouse credit notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditNotice:
    """A warehouse credit notice as the warehouse credit team keeps it."""

    code: str
    title: str
    owner_id: str
    country: str
    cost: float
    bytes_scanned: int
    description: str
    archived: bool
    column: str
    status: WarehouseCreditNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditNoticeStatus) -> bool:
        match self.status:
            case WarehouseCreditNoticeStatus.DRAFT:
                match next_:
                    case WarehouseCreditNoticeStatus.SUSPENDED:
                        return True
                return False
            case WarehouseCreditNoticeStatus.PENDING:
                return next_ == WarehouseCreditNoticeStatus.SUSPENDED
            case WarehouseCreditNoticeStatus.ACTIVE:
                match next_:
                    case WarehouseCreditNoticeStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditNoticeStatus.SUSPENDED:
                return next_ == WarehouseCreditNoticeStatus.CLOSED
        return False

    def move_to(self, next_: WarehouseCreditNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) * self.cost, 2)

    def copy(self) -> WarehouseCreditNotice:
        return WarehouseCreditNotice(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            country=self.country,
            cost=self.cost,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            archived=self.archived,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_warehouse_credit_notice(code: str, title: str) -> WarehouseCreditNotice:
    """Starts a warehouse credit notice in status draft."""
    return WarehouseCreditNotice(
        code=code,
        title=title,
        owner_id="",
        country="",
        cost=0.0,
        bytes_scanned=0,
        description="",
        archived=False,
        column="",
        status=WarehouseCreditNoticeStatus.DRAFT,
    )


class WarehouseCreditNoticeRule(Protocol):
    """A rule a warehouse credit notice must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditNotice) -> list[str]: ...


@dataclass
class WarehouseCreditNoticeTitleLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditNoticeAllowedCountryRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is unknown"]
        return []


@dataclass
class WarehouseCreditNoticeCostRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditNotice) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditNoticeRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditNoticeBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditNotice) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditNoticeOwnerIdLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditNotice) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditNoticeValidator:
    """Runs every rule of a warehouse credit notice."""

    rules: list[WarehouseCreditNoticeRule]

    def validate(self, item: WarehouseCreditNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_notice_validator() -> WarehouseCreditNoticeValidator:
    return WarehouseCreditNoticeValidator(
        rules=[WarehouseCreditNoticeTitleLengthRule(max_length=3600), WarehouseCreditNoticeAllowedCountryRule(allowed=["pending", "fallback", "adaptive"]), WarehouseCreditNoticeCostRangeRule(min=9.0, max=4756.1), WarehouseCreditNoticeRequiredCodeRule(message="warehouse credit notice needs an entry"), WarehouseCreditNoticeBytesScannedRangeRule(min=1000, max=86400), WarehouseCreditNoticeOwnerIdLengthRule(max_length=3600)],
    )


class WarehouseCreditNoticeStore(Protocol):
    """Keeps warehouse credit notices by code."""

    def find(self, code: str) -> WarehouseCreditNotice | None: ...

    def save(self, item: WarehouseCreditNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditNotice]: ...


@dataclass
class MemoryWarehouseCreditNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditNotice]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditNotice) -> None:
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

    def list(self) -> list[WarehouseCreditNotice]:
        out: list[WarehouseCreditNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_notice_store() -> WarehouseCreditNoticeStore:
    return MemoryWarehouseCreditNoticeStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditNoticeStore
    entries: dict[str, WarehouseCreditNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditNotice]:
        return self.inner.list()


def new_cached_warehouse_credit_notice_store(
    inner: MemoryWarehouseCreditNoticeStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditNoticeStore:
    return CachedWarehouseCreditNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditNoticeQuery:
    """Selects warehouse credit notices. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditNotice]) -> list[WarehouseCreditNotice]:
        matched: list[WarehouseCreditNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_notices(
    store: WarehouseCreditNoticeStore,
    query: WarehouseCreditNoticeQuery,
) -> list[WarehouseCreditNotice]:
    return query.apply(store.list())


class WarehouseCreditNoticeFactor(Protocol):
    """One step of the warehouse credit notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float: ...


@dataclass
class TieredWarehouseCreditNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWarehouseCreditNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWarehouseCreditNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWarehouseCreditNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryWarehouseCreditNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWarehouseCreditNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditNoticeEngine:
    """Runs the warehouse credit notice steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WarehouseCreditNotice) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_warehouse_credit_notice_engine(flags: Registry) -> WarehouseCreditNoticeEngine:
    return WarehouseCreditNoticeEngine(
        steps=[TieredWarehouseCreditNoticeAdjuster(bounds=[7557.0, 8090.0, 9421.0], rates=[1.17, 1.02, 0.97]), MinimumWarehouseCreditNoticeAdjuster(minimum=40.5), FlaggedWarehouseCreditNoticeAdjuster(flags=flags, flag="warehouse-credit-notice-weighted", percent=-8.6), RoundingWarehouseCreditNoticeAdjuster(step=0.25), CountryWarehouseCreditNoticeAdjuster(factors={"central": 0.99, "east": 1.34}), PercentWarehouseCreditNoticeAdjuster(percent=-6.0)],
        trace=[],
        floor=3.2,
        ceiling=59849.6,
    )


@dataclass
class WarehouseCreditNoticeView:
    """How screens and exports show a warehouse credit notice."""

    code_text: str
    title: str
    owner_id_text: str
    country_text: str
    cost_text: str
    bytes_scanned: str
    description_text: str
    archived: str
    column: str
    status_label: str


def to_warehouse_credit_notice_view(item: WarehouseCreditNotice) -> WarehouseCreditNoticeView:
    return WarehouseCreditNoticeView(
        code_text=item.code,
        title=truncate(item.title, 120),
        owner_id_text=truncate(item.owner_id, 64),
        country_text=item.country,
        cost_text=format(item.cost, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        description_text=item.description,
        archived=f"{item.archived}",
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_notice_views(items: list[WarehouseCreditNotice]) -> list[WarehouseCreditNoticeView]:
    views: list[WarehouseCreditNoticeView] = []
    for item in items:
        views.append(to_warehouse_credit_notice_view(item))
    return views


def sum_warehouse_credit_notice_view(view: WarehouseCreditNoticeView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_cost + float(parsed_bytes_scanned)


@dataclass
class WarehouseCreditNoticeReport:
    """Totals of warehouse credit notices by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_warehouse_credit_notice_report(
    title: str,
    items: list[WarehouseCreditNotice],
    clock: Clock,
) -> WarehouseCreditNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_warehouse_credit_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
