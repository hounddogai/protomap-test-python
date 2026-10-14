"""Manual query plan notices: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualQueryPlanNoticeStatus(StrEnum):
    """Where a manual query plan notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualQueryPlanNotice:
    """A manual query plan notice as the query plan team keeps it."""

    code: str
    title: str
    schema_version: int
    score: float
    batch_size: int
    discount: float
    owner_team: str
    budget: float
    model_id: str
    rate: float
    status: ManualQueryPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryPlanNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualQueryPlanNoticeStatus) -> bool:
        match self.status:
            case ManualQueryPlanNoticeStatus.OPEN:
                return next_ == ManualQueryPlanNoticeStatus.ARCHIVED
            case ManualQueryPlanNoticeStatus.IN_REVIEW:
                match next_:
                    case ManualQueryPlanNoticeStatus.RESOLVED | ManualQueryPlanNoticeStatus.ARCHIVED:
                        return True
                return False
            case ManualQueryPlanNoticeStatus.RESOLVED:
                match next_:
                    case ManualQueryPlanNoticeStatus.REOPENED:
                        return True
                return False
            case ManualQueryPlanNoticeStatus.REOPENED:
                return next_ == ManualQueryPlanNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualQueryPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.batch_size) - self.score, 2)

    def copy(self) -> ManualQueryPlanNotice:
        return ManualQueryPlanNotice(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            score=self.score,
            batch_size=self.batch_size,
            discount=self.discount,
            owner_team=self.owner_team,
            budget=self.budget,
            model_id=self.model_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_query_plan_notice(code: str, title: str) -> ManualQueryPlanNotice:
    """Starts a manual query plan notice in status open."""
    return ManualQueryPlanNotice(
        code=code,
        title=title,
        schema_version=0,
        score=0.0,
        batch_size=0,
        discount=0.0,
        owner_team="",
        budget=0.0,
        model_id="",
        rate=0.0,
        status=ManualQueryPlanNoticeStatus.OPEN,
    )


class ManualQueryPlanNoticeRule(Protocol):
    """A rule a manual query plan notice must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryPlanNotice) -> list[str]: ...


@dataclass
class ManualQueryPlanNoticeBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualQueryPlanNotice) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualQueryPlanNoticeTitleLengthRule:
    max_length: int

    def check(self, item: ManualQueryPlanNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryPlanNoticeRequiredTitleRule:
    message: str

    def check(self, item: ManualQueryPlanNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryPlanNoticeSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualQueryPlanNotice) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualQueryPlanNoticeValidator:
    """Runs every rule of a manual query plan notice."""

    rules: list[ManualQueryPlanNoticeRule]

    def validate(self, item: ManualQueryPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualQueryPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_plan_notice_validator() -> ManualQueryPlanNoticeValidator:
    return ManualQueryPlanNoticeValidator(
        rules=[ManualQueryPlanNoticeBatchSizeRangeRule(min=80, max=120), ManualQueryPlanNoticeTitleLengthRule(max_length=255), ManualQueryPlanNoticeRequiredTitleRule(message="manual query plan notice needs an entry"), ManualQueryPlanNoticeSchemaVersionRangeRule(min=1000, max=86400)],
    )


class ManualQueryPlanNoticeStore(Protocol):
    """Keeps manual query plan notices by code."""

    def find(self, code: str) -> ManualQueryPlanNotice | None: ...

    def save(self, item: ManualQueryPlanNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryPlanNotice]: ...


@dataclass
class MemoryManualQueryPlanNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryPlanNotice]
    order: list[str]

    def find(self, code: str) -> ManualQueryPlanNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryPlanNotice) -> None:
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

    def list(self) -> list[ManualQueryPlanNotice]:
        out: list[ManualQueryPlanNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_plan_notice_store() -> ManualQueryPlanNoticeStore:
    return MemoryManualQueryPlanNoticeStore(items={}, order=[])


@dataclass
class CachedManualQueryPlanNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryPlanNoticeStore
    entries: dict[str, ManualQueryPlanNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryPlanNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryPlanNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryPlanNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryPlanNotice]:
        return self.inner.list()


def new_cached_manual_query_plan_notice_store(
    inner: MemoryManualQueryPlanNoticeStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryPlanNoticeStore:
    return CachedManualQueryPlanNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryPlanNoticeQuery:
    """Selects manual query plan notices. Empty fields match all."""

    owner_team: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryPlanNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryPlanNotice]) -> list[ManualQueryPlanNotice]:
        matched: list[ManualQueryPlanNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_plan_notices(
    store: ManualQueryPlanNoticeStore,
    query: ManualQueryPlanNoticeQuery,
) -> list[ManualQueryPlanNotice]:
    return query.apply(store.list())


class ManualQueryPlanNoticeModifier(Protocol):
    """One step of the manual query plan notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQueryPlanNotice, value: float) -> float: ...


@dataclass
class CapManualQueryPlanNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQueryPlanNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualQueryPlanNoticeScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ManualQueryPlanNotice, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedManualQueryPlanNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualQueryPlanNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualQueryPlanNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQueryPlanNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualQueryPlanNoticeEngine:
    """Runs the manual query plan notice steps in order and keeps a trace of each."""

    steps: list[ManualQueryPlanNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualQueryPlanNotice) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ManualQueryPlanNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_query_plan_notice_engine(flags: Registry) -> ManualQueryPlanNoticeEngine:
    return ManualQueryPlanNoticeEngine(
        steps=[CapManualQueryPlanNoticeAdjuster(cap=12142.0), ManualQueryPlanNoticeScoreOffsetAdjuster(weight=1.63), FlaggedManualQueryPlanNoticeAdjuster(flags=flags, flag="manual-query-plan-notice-global", percent=1.7), RoundingManualQueryPlanNoticeAdjuster(step=0.05)],
        trace=[],
        floor=2.6,
        ceiling=9064.5,
    )


@dataclass
class ManualQueryPlanNoticeReport:
    """Totals of manual query plan notices by owner team."""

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


def build_manual_query_plan_notice_report(
    title: str,
    items: list[ManualQueryPlanNotice],
    clock: Clock,
) -> ManualQueryPlanNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualQueryPlanNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualQueryPlanNoticeService:
    """Moves manual query plan notices through their life cycle and keeps a journal of what it did."""

    store: ManualQueryPlanNoticeStore
    validator: ManualQueryPlanNoticeValidator
    clock: Clock
    journal: list[str]
    engine: ManualQueryPlanNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query plan notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQueryPlanNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query plan notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQueryPlanNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query plan notice {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_query_plan_notice_service(
    store: ManualQueryPlanNoticeStore,
    clock: Clock,
    flags: Registry,
) -> ManualQueryPlanNoticeService:
    return ManualQueryPlanNoticeService(
        store=store,
        validator=default_manual_query_plan_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_query_plan_notice_engine(flags),
    )


def normalize_manual_query_plan_notice_code(code: str) -> str:
    """Puts a manual query plan notice code in its canonical MQPN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQPN-"):
        return clean
    return f"MQPN-{clean.replace(' ', '-')}"


def manual_query_plan_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
