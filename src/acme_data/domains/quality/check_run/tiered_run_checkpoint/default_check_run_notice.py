"""Default check run notices: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultCheckRunNoticeStatus(StrEnum):
    """Where a default check run notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultCheckRunNotice:
    """One default check run notice, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    capacity: int
    approved: bool
    retries: int
    external_ref: str
    expires_at: int
    unit: str
    locale: str
    status: DefaultCheckRunNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCheckRunNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultCheckRunNoticeStatus) -> bool:
        match self.status:
            case DefaultCheckRunNoticeStatus.CREATED:
                match next_:
                    case DefaultCheckRunNoticeStatus.PUBLISHED | DefaultCheckRunNoticeStatus.RETIRED:
                        return True
                return False
            case DefaultCheckRunNoticeStatus.VALIDATED:
                match next_:
                    case DefaultCheckRunNoticeStatus.PUBLISHED:
                        return True
                return False
            case DefaultCheckRunNoticeStatus.PUBLISHED:
                match next_:
                    case DefaultCheckRunNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCheckRunNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default check run notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.retries) - float(self.expires_at), 2)

    def copy(self) -> DefaultCheckRunNotice:
        return DefaultCheckRunNotice(
            code=self.code,
            label=self.label,
            country=self.country,
            capacity=self.capacity,
            approved=self.approved,
            retries=self.retries,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            unit=self.unit,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_check_run_notice(code: str, label: str) -> DefaultCheckRunNotice:
    """Starts a default check run notice in status created."""
    return DefaultCheckRunNotice(
        code=code,
        label=label,
        country="",
        capacity=0,
        approved=False,
        retries=0,
        external_ref="",
        expires_at=0,
        unit="",
        locale="",
        status=DefaultCheckRunNoticeStatus.CREATED,
    )


class DefaultCheckRunNoticeRule(Protocol):
    """A rule a default check run notice must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCheckRunNotice) -> list[str]: ...


@dataclass
class DefaultCheckRunNoticeAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DefaultCheckRunNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is stale"]
        return []


@dataclass
class DefaultCheckRunNoticeRequiredCountryRule:
    message: str

    def check(self, item: DefaultCheckRunNotice) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCheckRunNoticeCountryLengthRule:
    max_length: int

    def check(self, item: DefaultCheckRunNotice) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCheckRunNoticeRequiredLabelRule:
    message: str

    def check(self, item: DefaultCheckRunNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCheckRunNoticeCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCheckRunNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCheckRunNoticeExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultCheckRunNotice) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCheckRunNoticeValidator:
    """Runs every rule of a default check run notice."""

    rules: list[DefaultCheckRunNoticeRule]

    def validate(self, item: DefaultCheckRunNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCheckRunNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCheckRunNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_check_run_notice_validator() -> DefaultCheckRunNoticeValidator:
    return DefaultCheckRunNoticeValidator(
        rules=[DefaultCheckRunNoticeAllowedUnitRule(allowed=[]), DefaultCheckRunNoticeRequiredCountryRule(message="default check run notice needs this field"), DefaultCheckRunNoticeCountryLengthRule(max_length=64), DefaultCheckRunNoticeRequiredLabelRule(message="default check run notice needs a value"), DefaultCheckRunNoticeCodePrefixRule(prefix="X"), DefaultCheckRunNoticeExternalRefLengthRule(max_length=255)],
    )


class DefaultCheckRunNoticeStore(Protocol):
    """Keeps default check run notices by code."""

    def find(self, code: str) -> DefaultCheckRunNotice | None: ...

    def save(self, item: DefaultCheckRunNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCheckRunNotice]: ...


@dataclass
class MemoryDefaultCheckRunNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCheckRunNotice]
    order: list[str]

    def find(self, code: str) -> DefaultCheckRunNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCheckRunNotice) -> None:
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

    def list(self) -> list[DefaultCheckRunNotice]:
        out: list[DefaultCheckRunNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_check_run_notice_store() -> DefaultCheckRunNoticeStore:
    return MemoryDefaultCheckRunNoticeStore(items={}, order=[])


@dataclass
class CachedDefaultCheckRunNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCheckRunNoticeStore
    entries: dict[str, DefaultCheckRunNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCheckRunNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCheckRunNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCheckRunNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCheckRunNotice]:
        return self.inner.list()


def new_cached_default_check_run_notice_store(
    inner: MemoryDefaultCheckRunNoticeStore,
    ttl: int,
    clock: Clock,
) -> DefaultCheckRunNoticeStore:
    return CachedDefaultCheckRunNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCheckRunNoticeQuery:
    """Selects default check run notices. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCheckRunNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCheckRunNotice]) -> list[DefaultCheckRunNotice]:
        matched: list[DefaultCheckRunNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_check_run_notices(
    store: DefaultCheckRunNoticeStore,
    query: DefaultCheckRunNoticeQuery,
) -> list[DefaultCheckRunNotice]:
    return query.apply(store.list())


class DefaultCheckRunNoticeStep(Protocol):
    """One step of the default check run notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float: ...


@dataclass
class MinimumDefaultCheckRunNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultCheckRunNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultCheckRunNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultCheckRunNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultCheckRunNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCheckRunNoticeRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DefaultCheckRunNotice, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class DefaultCheckRunNoticeEngine:
    """Runs the default check run notice steps in order and keeps a trace of each."""

    steps: list[DefaultCheckRunNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultCheckRunNotice) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCheckRunNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_check_run_notice_engine(flags: Registry) -> DefaultCheckRunNoticeEngine:
    return DefaultCheckRunNoticeEngine(
        steps=[MinimumDefaultCheckRunNoticeAdjuster(minimum=9.8), CapDefaultCheckRunNoticeAdjuster(cap=33973.0), PercentDefaultCheckRunNoticeAdjuster(percent=21.8), RoundingDefaultCheckRunNoticeAdjuster(step=1.0), FlaggedDefaultCheckRunNoticeAdjuster(flags=flags, flag="default-check-run-notice-capped", percent=6.9), DefaultCheckRunNoticeRetriesOffsetAdjuster(weight=0.11)],
        trace=[],
        floor=4.7,
        ceiling=50438.5,
    )


@dataclass
class DefaultCheckRunNoticeView:
    """How screens and exports show a default check run notice."""

    code: str
    label: str
    country: str
    capacity: str
    approved: str
    retries_text: str
    external_ref: str
    expires_at: str
    unit_text: str
    locale_text: str
    status_label: str


def to_default_check_run_notice_view(item: DefaultCheckRunNotice) -> DefaultCheckRunNoticeView:
    return DefaultCheckRunNoticeView(
        code=item.code,
        label=item.label,
        country=truncate(item.country, 80),
        capacity=str(item.capacity),
        approved=f"{item.approved}",
        retries_text=str(item.retries),
        external_ref=item.external_ref,
        expires_at=str(item.expires_at),
        unit_text=truncate(item.unit, 64),
        locale_text=truncate(item.locale, 120),
        status_label=f"{item.status}".upper(),
    )


def to_default_check_run_notice_views(items: list[DefaultCheckRunNotice]) -> list[DefaultCheckRunNoticeView]:
    views: list[DefaultCheckRunNoticeView] = []
    for item in items:
        views.append(to_default_check_run_notice_view(item))
    return views


def sum_default_check_run_notice_view(view: DefaultCheckRunNoticeView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_retries = int(view.retries_text)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_capacity) + float(parsed_retries) + float(parsed_expires_at)


@dataclass
class DefaultCheckRunNoticeManager:
    """Moves default check run notices through their life cycle and keeps a journal of what it did."""

    store: DefaultCheckRunNoticeStore
    validator: DefaultCheckRunNoticeValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCheckRunNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default check run notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCheckRunNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default check run notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCheckRunNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default check run notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_check_run_notice_manager(
    store: DefaultCheckRunNoticeStore,
    clock: Clock,
    flags: Registry,
) -> DefaultCheckRunNoticeManager:
    return DefaultCheckRunNoticeManager(
        store=store,
        validator=default_default_check_run_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_default_check_run_notice_engine(flags),
    )


def default_check_run_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_check_run_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
