"""Strict certification notices: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.regional_classification_checkpoint.pending_classification_threshold import (
    PendingClassificationThreshold,
    normalize_pending_classification_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StrictCertificationNoticeStatus(StrEnum):
    """Where a strict certification notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictCertificationNotice:
    """A strict certification notice. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    starts_at: int
    quantity: int
    retries: int
    active: bool
    watermark: int
    sequence: int
    timezone: str
    status: StrictCertificationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCertificationNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictCertificationNoticeStatus) -> bool:
        match self.status:
            case StrictCertificationNoticeStatus.NEW:
                match next_:
                    case StrictCertificationNoticeStatus.RUNNING | StrictCertificationNoticeStatus.FAILED:
                        return True
                return False
            case StrictCertificationNoticeStatus.QUEUED:
                return next_ == StrictCertificationNoticeStatus.FAILED
            case StrictCertificationNoticeStatus.RUNNING:
                return next_ == StrictCertificationNoticeStatus.DONE or next_ == StrictCertificationNoticeStatus.FAILED
            case StrictCertificationNoticeStatus.DONE:
                match next_:
                    case StrictCertificationNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCertificationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict certification notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.watermark) - self.drift, 2)

    def copy(self) -> StrictCertificationNotice:
        return StrictCertificationNotice(
            code=self.code,
            title=self.title,
            drift=self.drift,
            starts_at=self.starts_at,
            quantity=self.quantity,
            retries=self.retries,
            active=self.active,
            watermark=self.watermark,
            sequence=self.sequence,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_certification_notice(code: str, title: str) -> StrictCertificationNotice:
    """Starts a strict certification notice in status new."""
    return StrictCertificationNotice(
        code=code,
        title=title,
        drift=0.0,
        starts_at=0,
        quantity=0,
        retries=0,
        active=False,
        watermark=0,
        sequence=0,
        timezone="",
        status=StrictCertificationNoticeStatus.NEW,
    )


class StrictCertificationNoticeRule(Protocol):
    """A rule a strict certification notice must pass. Check returns its problems, or none."""

    def check(self, item: StrictCertificationNotice) -> list[str]: ...


@dataclass
class StrictCertificationNoticeCodeLengthRule:
    max_length: int

    def check(self, item: StrictCertificationNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCertificationNoticeActiveGuardRule:
    limit: float

    def check(self, item: StrictCertificationNotice) -> list[str]:
        if item.active and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while active"]
        return []


@dataclass
class StrictCertificationNoticeTimezoneLengthRule:
    max_length: int

    def check(self, item: StrictCertificationNotice) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCertificationNoticeValidator:
    """Runs every rule of a strict certification notice."""

    rules: list[StrictCertificationNoticeRule]

    def validate(self, item: StrictCertificationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictCertificationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCertificationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_certification_notice_validator() -> StrictCertificationNoticeValidator:
    return StrictCertificationNoticeValidator(
        rules=[StrictCertificationNoticeCodeLengthRule(max_length=3600), StrictCertificationNoticeActiveGuardRule(limit=4.0), StrictCertificationNoticeTimezoneLengthRule(max_length=86400)],
    )


class StrictCertificationNoticeStore(Protocol):
    """Keeps strict certification notices by code."""

    def find(self, code: str) -> StrictCertificationNotice | None: ...

    def save(self, item: StrictCertificationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCertificationNotice]: ...


@dataclass
class MemoryStrictCertificationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCertificationNotice]
    order: list[str]

    def find(self, code: str) -> StrictCertificationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCertificationNotice) -> None:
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

    def list(self) -> list[StrictCertificationNotice]:
        out: list[StrictCertificationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_certification_notice_store() -> StrictCertificationNoticeStore:
    return MemoryStrictCertificationNoticeStore(items={}, order=[])


@dataclass
class CachedStrictCertificationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCertificationNoticeStore
    entries: dict[str, StrictCertificationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCertificationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCertificationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCertificationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCertificationNotice]:
        return self.inner.list()


def new_cached_strict_certification_notice_store(
    inner: MemoryStrictCertificationNoticeStore,
    ttl: int,
    clock: Clock,
) -> StrictCertificationNoticeStore:
    return CachedStrictCertificationNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCertificationNoticeQuery:
    """Selects strict certification notices. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCertificationNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCertificationNotice]) -> list[StrictCertificationNotice]:
        matched: list[StrictCertificationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_certification_notices(
    store: StrictCertificationNoticeStore,
    query: StrictCertificationNoticeQuery,
) -> list[StrictCertificationNotice]:
    return query.apply(store.list())


class StrictCertificationNoticeModifier(Protocol):
    """One step of the strict certification notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCertificationNotice, value: float) -> float: ...


@dataclass
class FlaggedStrictCertificationNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictCertificationNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictCertificationNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictCertificationNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictCertificationNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictCertificationNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictCertificationNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictCertificationNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictCertificationNoticeSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: StrictCertificationNotice, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class TitleStrictCertificationNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictCertificationNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictCertificationNoticeEngine:
    """Runs the strict certification notice steps in order and keeps a trace of each."""

    steps: list[StrictCertificationNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictCertificationNotice) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[StrictCertificationNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_certification_notice_engine(flags: Registry) -> StrictCertificationNoticeEngine:
    return StrictCertificationNoticeEngine(
        steps=[FlaggedStrictCertificationNoticeAdjuster(flags=flags, flag="strict-certification-notice-pending", percent=1.6), TieredStrictCertificationNoticeAdjuster(bounds=[6193.0, 6691.0, 9116.0], rates=[1.16, 0.83, 0.92]), MinimumStrictCertificationNoticeAdjuster(minimum=5.9), RoundingStrictCertificationNoticeAdjuster(step=0.25), StrictCertificationNoticeSequenceOffsetAdjuster(weight=1.65), TitleStrictCertificationNoticeAdjuster(factors={"east": 1.0})],
        trace=[],
        floor=2.8,
        ceiling=43661.5,
    )


@dataclass
class StrictCertificationNoticeView:
    """How screens and exports show a strict certification notice."""

    code_text: str
    title: str
    drift_text: str
    starts_at: str
    quantity: str
    retries: str
    active: str
    watermark: str
    sequence: str
    timezone: str
    status_label: str


def to_strict_certification_notice_view(item: StrictCertificationNotice) -> StrictCertificationNoticeView:
    return StrictCertificationNoticeView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 64),
        drift_text=format(item.drift, ".2f"),
        starts_at=str(item.starts_at),
        quantity=str(item.quantity),
        retries=str(item.retries),
        active=f"{item.active}",
        watermark=str(item.watermark),
        sequence=str(item.sequence),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_strict_certification_notice_views(
    items: list[StrictCertificationNotice],
) -> list[StrictCertificationNoticeView]:
    views: list[StrictCertificationNoticeView] = []
    for item in items:
        views.append(to_strict_certification_notice_view(item))
    return views


def sum_strict_certification_notice_view(view: StrictCertificationNoticeView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_starts_at = int(view.starts_at)
    parsed_quantity = int(view.quantity)
    return parsed_drift + float(parsed_starts_at) + float(parsed_quantity)


@dataclass
class StrictCertificationNoticeService:
    """Moves strict certification notices through their life cycle and keeps a journal of what it did."""

    store: StrictCertificationNoticeStore
    validator: StrictCertificationNoticeValidator
    clock: Clock
    journal: list[str]
    engine: StrictCertificationNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict certification notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCertificationNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict certification notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCertificationNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict certification notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_certification_notice_service(
    store: StrictCertificationNoticeStore,
    clock: Clock,
    flags: Registry,
) -> StrictCertificationNoticeService:
    return StrictCertificationNoticeService(
        store=store,
        validator=default_strict_certification_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_certification_notice_engine(flags),
    )


def strict_certification_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_certification_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def strict_certification_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_strict_certification_notice_code(code: str) -> str:
    """Puts a strict certification notice code in its canonical SCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCN-"):
        return clean
    return f"SCN-{clean.replace(' ', '-')}"


def summarize_pending_classification_thresholds_for_notice(
    items: list[PendingClassificationThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_strict_certification_notices_from_threshold(
    items: list[PendingClassificationThreshold],
) -> list[StrictCertificationNotice]:
    out: list[StrictCertificationNotice] = []
    for item in items:
        derived = new_strict_certification_notice(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_strict_certification_notice(item: StrictCertificationNotice) -> str:
    return normalize_pending_classification_threshold_code(item.code)
