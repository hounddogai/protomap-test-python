"""Strict connector notices: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_draft.pending_connector_threshold import (
    PendingConnectorThreshold,
    pending_connector_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictConnectorNoticeStatus(StrEnum):
    """Where a strict connector notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictConnectorNotice:
    """A strict connector notice as the connector team keeps it."""

    code: str
    title: str
    created_at: int
    weight: float
    owner_id: str
    version: int
    locale: str
    grace_days: int
    model_id: str
    sample_rate: float
    timezone: str
    status: StrictConnectorNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConnectorNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictConnectorNoticeStatus) -> bool:
        match self.status:
            case StrictConnectorNoticeStatus.CREATED:
                return next_ == StrictConnectorNoticeStatus.PUBLISHED or next_ == StrictConnectorNoticeStatus.RETIRED
            case StrictConnectorNoticeStatus.VALIDATED:
                return next_ == StrictConnectorNoticeStatus.PUBLISHED
            case StrictConnectorNoticeStatus.PUBLISHED:
                match next_:
                    case StrictConnectorNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConnectorNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict connector notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'strict connector notice'} {self.code}"

    def projected_total(self) -> float:
        return round(self.weight * self.sample_rate, 2)

    def copy(self) -> StrictConnectorNotice:
        return StrictConnectorNotice(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            weight=self.weight,
            owner_id=self.owner_id,
            version=self.version,
            locale=self.locale,
            grace_days=self.grace_days,
            model_id=self.model_id,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_connector_notice(code: str, title: str) -> StrictConnectorNotice:
    """Starts a strict connector notice in status created."""
    return StrictConnectorNotice(
        code=code,
        title=title,
        created_at=0,
        weight=0.0,
        owner_id="",
        version=0,
        locale="",
        grace_days=0,
        model_id="",
        sample_rate=0.0,
        timezone="",
        status=StrictConnectorNoticeStatus.CREATED,
    )


class StrictConnectorNoticeRule(Protocol):
    """A rule a strict connector notice must pass. Check returns its problems, or none."""

    def check(self, item: StrictConnectorNotice) -> list[str]: ...


@dataclass
class StrictConnectorNoticeCodeLengthRule:
    max_length: int

    def check(self, item: StrictConnectorNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConnectorNoticeWeightRangeRule:
    min: float
    max: float

    def check(self, item: StrictConnectorNotice) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConnectorNoticeRequiredCodeRule:
    message: str

    def check(self, item: StrictConnectorNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConnectorNoticeValidator:
    """Runs every rule of a strict connector notice."""

    rules: list[StrictConnectorNoticeRule]

    def validate(self, item: StrictConnectorNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConnectorNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConnectorNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_connector_notice_validator() -> StrictConnectorNoticeValidator:
    return StrictConnectorNoticeValidator(
        rules=[StrictConnectorNoticeCodeLengthRule(max_length=1000), StrictConnectorNoticeWeightRangeRule(min=5.9, max=3052.4), StrictConnectorNoticeRequiredCodeRule(message="strict connector notice needs an entry")],
    )


class StrictConnectorNoticeStore(Protocol):
    """Keeps strict connector notices by code."""

    def find(self, code: str) -> StrictConnectorNotice | None: ...

    def save(self, item: StrictConnectorNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConnectorNotice]: ...


@dataclass
class MemoryStrictConnectorNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConnectorNotice]
    order: list[str]

    def find(self, code: str) -> StrictConnectorNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConnectorNotice) -> None:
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

    def list(self) -> list[StrictConnectorNotice]:
        out: list[StrictConnectorNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_connector_notice_store() -> StrictConnectorNoticeStore:
    return MemoryStrictConnectorNoticeStore(items={}, order=[])


@dataclass
class CachedStrictConnectorNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConnectorNoticeStore
    entries: dict[str, StrictConnectorNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConnectorNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConnectorNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConnectorNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConnectorNotice]:
        return self.inner.list()


def new_cached_strict_connector_notice_store(
    inner: MemoryStrictConnectorNoticeStore,
    ttl: int,
    clock: Clock,
) -> StrictConnectorNoticeStore:
    return CachedStrictConnectorNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConnectorNoticeQuery:
    """Selects strict connector notices. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConnectorNotice) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConnectorNotice]) -> list[StrictConnectorNotice]:
        matched: list[StrictConnectorNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_connector_notices(
    store: StrictConnectorNoticeStore,
    query: StrictConnectorNoticeQuery,
) -> list[StrictConnectorNotice]:
    return query.apply(store.list())


class StrictConnectorNoticeAdjuster(Protocol):
    """One step of the strict connector notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConnectorNotice, value: float) -> float: ...


@dataclass
class StrictConnectorNoticeCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: StrictConnectorNotice, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedStrictConnectorNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictConnectorNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictConnectorNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictConnectorNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictConnectorNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictConnectorNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictConnectorNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConnectorNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleStrictConnectorNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StrictConnectorNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictConnectorNoticeEngine:
    """Runs the strict connector notice steps in order and keeps a trace of each."""

    steps: list[StrictConnectorNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictConnectorNotice) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictConnectorNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_connector_notice_engine(flags: Registry) -> StrictConnectorNoticeEngine:
    return StrictConnectorNoticeEngine(
        steps=[StrictConnectorNoticeCreatedAtOffsetAdjuster(weight=1.52), FlaggedStrictConnectorNoticeAdjuster(flags=flags, flag="strict-connector-notice-capped", percent=7.8), PercentStrictConnectorNoticeAdjuster(percent=-7.2), RoundingStrictConnectorNoticeAdjuster(step=1.0), TieredStrictConnectorNoticeAdjuster(bounds=[1112.0, 9220.0], rates=[1.03, 1.14]), LocaleStrictConnectorNoticeAdjuster(factors={"online": 1.34})],
        trace=[],
        floor=3.0,
        ceiling=36431.0,
    )


@dataclass
class StrictConnectorNoticeView:
    """How screens and exports show a strict connector notice."""

    code: str
    title: str
    created_at: str
    weight: str
    owner_id: str
    version: str
    locale: str
    grace_days: str
    model_id_text: str
    sample_rate: str
    timezone_text: str
    status_label: str


def to_strict_connector_notice_view(item: StrictConnectorNotice) -> StrictConnectorNoticeView:
    return StrictConnectorNoticeView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        weight=format(item.weight, ".2f"),
        owner_id=truncate(item.owner_id, 120),
        version=str(item.version),
        locale=truncate(item.locale, 64),
        grace_days=str(item.grace_days),
        model_id_text=item.model_id,
        sample_rate=format(item.sample_rate, ".2f"),
        timezone_text=truncate(item.timezone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_strict_connector_notice_views(items: list[StrictConnectorNotice]) -> list[StrictConnectorNoticeView]:
    views: list[StrictConnectorNoticeView] = []
    for item in items:
        views.append(to_strict_connector_notice_view(item))
    return views


def sum_strict_connector_notice_view(view: StrictConnectorNoticeView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_weight = float(view.weight)
    parsed_version = int(view.version)
    return float(parsed_created_at) + parsed_weight + float(parsed_version)


@dataclass
class StrictConnectorNoticeReport:
    """Totals of strict connector notices by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_strict_connector_notice_report(
    title: str,
    items: list[StrictConnectorNotice],
    clock: Clock,
) -> StrictConnectorNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictConnectorNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConnectorNoticeDesk:
    """Moves strict connector notices through their life cycle and keeps a journal of what it did."""

    store: StrictConnectorNoticeStore
    validator: StrictConnectorNoticeValidator
    clock: Clock
    journal: list[str]
    engine: StrictConnectorNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConnectorNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConnectorNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_strict_connector_notice_desk(
    store: StrictConnectorNoticeStore,
    clock: Clock,
    flags: Registry,
) -> StrictConnectorNoticeDesk:
    return StrictConnectorNoticeDesk(
        store=store,
        validator=default_strict_connector_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_connector_notice_engine(flags),
    )


def strict_connector_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56678.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56678.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_connector_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_strict_connector_notice_code(code: str) -> str:
    """Puts a strict connector notice code in its canonical SCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCN-"):
        return clean
    return f"SCN-{clean.replace(' ', '-')}"


def strict_connector_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_pending_connector_thresholds_for_notice(items: list[PendingConnectorThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_strict_connector_notices_from_threshold(
    items: list[PendingConnectorThreshold],
) -> list[StrictConnectorNotice]:
    out: list[StrictConnectorNotice] = []
    for item in items:
        derived = new_strict_connector_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_strict_connector_notice(item: StrictConnectorNotice) -> str:
    return pending_connector_threshold_bucket(item.projected_total())
