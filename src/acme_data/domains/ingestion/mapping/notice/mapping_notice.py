"""Mapping notices: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class MappingNoticeStatus(StrEnum):
    """Where a mapping notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingNotice:
    """The record of a mapping notice and its current status."""

    code: str
    title: str
    updated_at: int
    attributes: dict[str, str]
    country: str
    model_id: str
    status: MappingNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingNoticeStatus) -> bool:
        match self.status:
            case MappingNoticeStatus.DRAFT:
                match next_:
                    case MappingNoticeStatus.SUSPENDED:
                        return True
                return False
            case MappingNoticeStatus.PENDING:
                return next_ == MappingNoticeStatus.SUSPENDED or next_ == MappingNoticeStatus.CLOSED
            case MappingNoticeStatus.ACTIVE:
                match next_:
                    case MappingNoticeStatus.SUSPENDED | MappingNoticeStatus.CLOSED:
                        return True
                return False
            case MappingNoticeStatus.SUSPENDED:
                match next_:
                    case MappingNoticeStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'mapping notice'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> MappingNotice:
        return MappingNotice(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            attributes=self.attributes,
            country=self.country,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_mapping_notice(code: str, title: str) -> MappingNotice:
    """Starts a mapping notice in status draft."""
    return MappingNotice(
        code=code,
        title=title,
        updated_at=0,
        attributes={},
        country="",
        model_id="",
        status=MappingNoticeStatus.DRAFT,
    )


class MappingNoticeRule(Protocol):
    """A rule a mapping notice must pass. Check returns its problems, or none."""

    def check(self, item: MappingNotice) -> list[str]: ...


@dataclass
class MappingNoticeCodePrefixRule:
    prefix: str

    def check(self, item: MappingNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingNoticeCountryLengthRule:
    max_length: int

    def check(self, item: MappingNotice) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingNoticeRequiredCountryRule:
    message: str

    def check(self, item: MappingNotice) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingNoticeTitleLengthRule:
    max_length: int

    def check(self, item: MappingNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingNoticeCodeLengthRule:
    max_length: int

    def check(self, item: MappingNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingNoticeModelIdLengthRule:
    max_length: int

    def check(self, item: MappingNotice) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingNoticeValidator:
    """Runs every rule of a mapping notice."""

    rules: list[MappingNoticeRule]

    def validate(self, item: MappingNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_notice_validator() -> MappingNoticeValidator:
    return MappingNoticeValidator(
        rules=[MappingNoticeCodePrefixRule(prefix="REF"), MappingNoticeCountryLengthRule(max_length=1000), MappingNoticeRequiredCountryRule(message="mapping notice needs this field"), MappingNoticeTitleLengthRule(max_length=120), MappingNoticeCodeLengthRule(max_length=86400), MappingNoticeModelIdLengthRule(max_length=80)],
    )


class MappingNoticeStore(Protocol):
    """Keeps mapping notices by code."""

    def find(self, code: str) -> MappingNotice | None: ...

    def save(self, item: MappingNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingNotice]: ...


@dataclass
class MemoryMappingNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingNotice]
    order: list[str]

    def find(self, code: str) -> MappingNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingNotice) -> None:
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

    def list(self) -> list[MappingNotice]:
        out: list[MappingNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_notice_store() -> MappingNoticeStore:
    return MemoryMappingNoticeStore(items={}, order=[])


@dataclass
class CachedMappingNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingNoticeStore
    entries: dict[str, MappingNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingNotice]:
        return self.inner.list()


def new_cached_mapping_notice_store(inner: MemoryMappingNoticeStore, ttl: int, clock: Clock) -> MappingNoticeStore:
    return CachedMappingNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingNoticeQuery:
    """Selects mapping notices. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingNotice]) -> list[MappingNotice]:
        matched: list[MappingNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_notices(store: MappingNoticeStore, query: MappingNoticeQuery) -> list[MappingNotice]:
    return query.apply(store.list())


class MappingNoticeFactor(Protocol):
    """One step of the mapping notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingNotice, value: float) -> float: ...


@dataclass
class CountryMappingNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: MappingNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMappingNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingNoticeUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: MappingNotice, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredMappingNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumMappingNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMappingNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingNoticeEngine:
    """Runs the mapping notice steps in order and keeps a trace of each."""

    steps: list[MappingNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingNotice) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[MappingNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_notice_engine(flags: Registry) -> MappingNoticeEngine:
    return MappingNoticeEngine(
        steps=[CountryMappingNoticeAdjuster(factors={"online": 1.17, "central": 0.78}), FlaggedMappingNoticeAdjuster(flags=flags, flag="mapping-notice-batched", percent=-9.6), MappingNoticeUpdatedAtOffsetAdjuster(weight=0.31), TieredMappingNoticeAdjuster(bounds=[2083.0, 9511.0], rates=[1.05, 0.86]), MinimumMappingNoticeAdjuster(minimum=40.7), PercentMappingNoticeAdjuster(percent=4.0)],
        trace=[],
        floor=4.8,
        ceiling=94996.3,
    )


@dataclass
class MappingNoticeView:
    """How screens and exports show a mapping notice."""

    code: str
    title: str
    updated_at: str
    country: str
    model_id_text: str
    status_label: str


def to_mapping_notice_view(item: MappingNotice) -> MappingNoticeView:
    return MappingNoticeView(
        code=truncate(item.code, 120),
        title=item.title,
        updated_at=str(item.updated_at),
        country=item.country,
        model_id_text=truncate(item.model_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_notice_views(items: list[MappingNotice]) -> list[MappingNoticeView]:
    views: list[MappingNoticeView] = []
    for item in items:
        views.append(to_mapping_notice_view(item))
    return views


def sum_mapping_notice_view(view: MappingNoticeView) -> float:
    parsed_updated_at = int(view.updated_at)
    return float(parsed_updated_at)


@dataclass
class MappingNoticeWorkflow:
    """Moves mapping notices through their life cycle and keeps a journal of what it did."""

    store: MappingNoticeStore
    validator: MappingNoticeValidator
    clock: Clock
    journal: list[str]
    engine: MappingNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingNoticeStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingNoticeStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_notice_workflow(store: MappingNoticeStore, clock: Clock, flags: Registry) -> MappingNoticeWorkflow:
    return MappingNoticeWorkflow(
        store=store,
        validator=default_mapping_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_notice_engine(flags),
    )


def mapping_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_mapping_notice_code(code: str) -> str:
    """Puts a mapping notice code in its canonical MN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MN-"):
        return clean
    return f"MN-{clean.replace(' ', '-')}"


def mapping_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
