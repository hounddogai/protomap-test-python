"""Dimension notices: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionNoticeStatus(StrEnum):
    """Where a dimension notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DimensionNotice:
    """A dimension notice. Its code is unique within a tenant."""

    code: str
    title: str
    active: bool
    limit: int
    region: str
    ceiling: float
    bytes_scanned: int
    segment: str
    grace_days: int
    model_id: str
    status: DimensionNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DimensionNoticeStatus) -> bool:
        match self.status:
            case DimensionNoticeStatus.IDLE:
                return next_ == DimensionNoticeStatus.STOPPED
            case DimensionNoticeStatus.WARMING:
                return next_ == DimensionNoticeStatus.DRAINING or next_ == DimensionNoticeStatus.STOPPED
            case DimensionNoticeStatus.READY:
                match next_:
                    case DimensionNoticeStatus.DRAINING | DimensionNoticeStatus.STOPPED:
                        return True
                return False
            case DimensionNoticeStatus.DRAINING:
                match next_:
                    case DimensionNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dimension notice'} {self.code}"

    def effective_value(self) -> float:
        return round(self.ceiling - float(self.bytes_scanned), 2)

    def copy(self) -> DimensionNotice:
        return DimensionNotice(
            code=self.code,
            title=self.title,
            active=self.active,
            limit=self.limit,
            region=self.region,
            ceiling=self.ceiling,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            grace_days=self.grace_days,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dimension_notice(code: str, title: str) -> DimensionNotice:
    """Starts a dimension notice in status idle."""
    return DimensionNotice(
        code=code,
        title=title,
        active=False,
        limit=0,
        region="",
        ceiling=0.0,
        bytes_scanned=0,
        segment="",
        grace_days=0,
        model_id="",
        status=DimensionNoticeStatus.IDLE,
    )


class DimensionNoticeRule(Protocol):
    """A rule a dimension notice must pass. Check returns its problems, or none."""

    def check(self, item: DimensionNotice) -> list[str]: ...


@dataclass
class DimensionNoticeCodePrefixRule:
    prefix: str

    def check(self, item: DimensionNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionNoticeRequiredTitleRule:
    message: str

    def check(self, item: DimensionNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionNoticeLimitRangeRule:
    min: int
    max: int

    def check(self, item: DimensionNotice) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class DimensionNoticeCodeLengthRule:
    max_length: int

    def check(self, item: DimensionNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionNoticeCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DimensionNotice) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionNoticeValidator:
    """Runs every rule of a dimension notice."""

    rules: list[DimensionNoticeRule]

    def validate(self, item: DimensionNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_notice_validator() -> DimensionNoticeValidator:
    return DimensionNoticeValidator(
        rules=[DimensionNoticeCodePrefixRule(prefix="REF"), DimensionNoticeRequiredTitleRule(message="dimension notice needs an entry"), DimensionNoticeLimitRangeRule(min=1000, max=3600), DimensionNoticeCodeLengthRule(max_length=120), DimensionNoticeCeilingRangeRule(min=2.4, max=2294.6)],
    )


class DimensionNoticeStore(Protocol):
    """Keeps dimension notices by code."""

    def find(self, code: str) -> DimensionNotice | None: ...

    def save(self, item: DimensionNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionNotice]: ...


@dataclass
class MemoryDimensionNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionNotice]
    order: list[str]

    def find(self, code: str) -> DimensionNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionNotice) -> None:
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

    def list(self) -> list[DimensionNotice]:
        out: list[DimensionNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_notice_store() -> DimensionNoticeStore:
    return MemoryDimensionNoticeStore(items={}, order=[])


@dataclass
class CachedDimensionNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionNoticeStore
    entries: dict[str, DimensionNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionNotice]:
        return self.inner.list()


def new_cached_dimension_notice_store(
    inner: MemoryDimensionNoticeStore,
    ttl: int,
    clock: Clock,
) -> DimensionNoticeStore:
    return CachedDimensionNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionNoticeQuery:
    """Selects dimension notices. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionNotice) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionNotice]) -> list[DimensionNotice]:
        matched: list[DimensionNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_notices(store: DimensionNoticeStore, query: DimensionNoticeQuery) -> list[DimensionNotice]:
    return query.apply(store.list())


class DimensionNoticeFactor(Protocol):
    """One step of the dimension notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionNotice, value: float) -> float: ...


@dataclass
class CapDimensionNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDimensionNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionDimensionNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DimensionNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionNoticeBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: DimensionNotice, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class DimensionNoticeEngine:
    """Runs the dimension notice steps in order and keeps a trace of each."""

    steps: list[DimensionNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionNotice) -> float:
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

    def evaluate_all(self, items: list[DimensionNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_notice_engine(flags: Registry) -> DimensionNoticeEngine:
    return DimensionNoticeEngine(
        steps=[CapDimensionNoticeAdjuster(cap=18264.0), FlaggedDimensionNoticeAdjuster(flags=flags, flag="dimension-notice-global", percent=0.8), RegionDimensionNoticeAdjuster(factors={"retail": 1.07, "west": 1.03, "south": 1.33}), DimensionNoticeBytesScannedOffsetAdjuster(weight=1.36)],
        trace=[],
        floor=0.8,
        ceiling=71808.0,
    )


@dataclass
class DimensionNoticeView:
    """How screens and exports show a dimension notice."""

    code: str
    title_text: str
    active: str
    limit_text: str
    region_text: str
    ceiling: str
    bytes_scanned: str
    segment_text: str
    grace_days: str
    model_id: str
    status_label: str


def to_dimension_notice_view(item: DimensionNotice) -> DimensionNoticeView:
    return DimensionNoticeView(
        code=truncate(item.code, 40),
        title_text=item.title,
        active=f"{item.active}",
        limit_text=str(item.limit),
        region_text=item.region,
        ceiling=format(item.ceiling, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        segment_text=truncate(item.segment, 120),
        grace_days=str(item.grace_days),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_notice_views(items: list[DimensionNotice]) -> list[DimensionNoticeView]:
    views: list[DimensionNoticeView] = []
    for item in items:
        views.append(to_dimension_notice_view(item))
    return views


def sum_dimension_notice_view(view: DimensionNoticeView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_ceiling = float(view.ceiling)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_limit) + parsed_ceiling + float(parsed_bytes_scanned)


@dataclass
class DimensionNoticeReport:
    """Totals of dimension notices by region."""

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


def build_dimension_notice_report(title: str, items: list[DimensionNotice], clock: Clock) -> DimensionNoticeReport:
    groups: dict[str, list[DimensionNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DimensionNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionNoticeWorkflow:
    """Moves dimension notices through their life cycle and keeps a journal of what it did."""

    store: DimensionNoticeStore
    validator: DimensionNoticeValidator
    clock: Clock
    journal: list[str]
    engine: DimensionNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionNoticeStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionNoticeStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_dimension_notice_workflow(
    store: DimensionNoticeStore,
    clock: Clock,
    flags: Registry,
) -> DimensionNoticeWorkflow:
    return DimensionNoticeWorkflow(
        store=store,
        validator=default_dimension_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_notice_engine(flags),
    )


def dimension_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_dimension_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
