"""Certification notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CertificationNoticeStatus(StrEnum):
    """Where a certification notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationNotice:
    """One certification notice, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    label: str
    approved: bool
    description: str
    column: str
    category: str
    country: str
    status: CertificationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationNoticeStatus) -> bool:
        match self.status:
            case CertificationNoticeStatus.CREATED:
                match next_:
                    case CertificationNoticeStatus.PUBLISHED:
                        return True
                return False
            case CertificationNoticeStatus.VALIDATED:
                return next_ == CertificationNoticeStatus.PUBLISHED
            case CertificationNoticeStatus.PUBLISHED:
                return next_ == CertificationNoticeStatus.RETIRED
        return False

    def move_to(self, next_: CertificationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> CertificationNotice:
        return CertificationNotice(
            code=self.code,
            title=self.title,
            retries=self.retries,
            label=self.label,
            approved=self.approved,
            description=self.description,
            column=self.column,
            category=self.category,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_certification_notice(code: str, title: str) -> CertificationNotice:
    """Starts a certification notice in status created."""
    return CertificationNotice(
        code=code,
        title=title,
        retries=0,
        label="",
        approved=False,
        description="",
        column="",
        category="",
        country="",
        status=CertificationNoticeStatus.CREATED,
    )


class CertificationNoticeRule(Protocol):
    """A rule a certification notice must pass. Check returns its problems, or none."""

    def check(self, item: CertificationNotice) -> list[str]: ...


@dataclass
class CertificationNoticeTitleLengthRule:
    max_length: int

    def check(self, item: CertificationNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationNoticeCodePrefixRule:
    prefix: str

    def check(self, item: CertificationNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationNoticeLabelLengthRule:
    max_length: int

    def check(self, item: CertificationNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationNoticeDescriptionLengthRule:
    max_length: int

    def check(self, item: CertificationNotice) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationNoticeValidator:
    """Runs every rule of a certification notice."""

    rules: list[CertificationNoticeRule]

    def validate(self, item: CertificationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_notice_validator() -> CertificationNoticeValidator:
    return CertificationNoticeValidator(
        rules=[CertificationNoticeTitleLengthRule(max_length=3600), CertificationNoticeCodePrefixRule(prefix="Q"), CertificationNoticeLabelLengthRule(max_length=3600), CertificationNoticeDescriptionLengthRule(max_length=32)],
    )


class CertificationNoticeStore(Protocol):
    """Keeps certification notices by code."""

    def find(self, code: str) -> CertificationNotice | None: ...

    def save(self, item: CertificationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationNotice]: ...


@dataclass
class MemoryCertificationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationNotice]
    order: list[str]

    def find(self, code: str) -> CertificationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationNotice) -> None:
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

    def list(self) -> list[CertificationNotice]:
        out: list[CertificationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_notice_store() -> CertificationNoticeStore:
    return MemoryCertificationNoticeStore(items={}, order=[])


@dataclass
class CachedCertificationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationNoticeStore
    entries: dict[str, CertificationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationNotice]:
        return self.inner.list()


def new_cached_certification_notice_store(
    inner: MemoryCertificationNoticeStore,
    ttl: int,
    clock: Clock,
) -> CertificationNoticeStore:
    return CachedCertificationNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationNoticeQuery:
    """Selects certification notices. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationNotice) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationNotice]) -> list[CertificationNotice]:
        matched: list[CertificationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_notices(
    store: CertificationNoticeStore,
    query: CertificationNoticeQuery,
) -> list[CertificationNotice]:
    return query.apply(store.list())


class CertificationNoticeModifier(Protocol):
    """One step of the certification notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationNotice, value: float) -> float: ...


@dataclass
class CategoryCertificationNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CertificationNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationNoticeRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: CertificationNotice, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedCertificationNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCertificationNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationNoticeEngine:
    """Runs the certification notice steps in order and keeps a trace of each."""

    steps: list[CertificationNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationNotice) -> float:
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

    def evaluate_all(self, items: list[CertificationNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_notice_engine(flags: Registry) -> CertificationNoticeEngine:
    return CertificationNoticeEngine(
        steps=[CategoryCertificationNoticeAdjuster(factors={"south": 1.23, "retail": 1.24}), CertificationNoticeRetriesOffsetAdjuster(weight=0.29), FlaggedCertificationNoticeAdjuster(flags=flags, flag="certification-notice-pending", percent=6.0), PercentCertificationNoticeAdjuster(percent=9.8)],
        trace=[],
        floor=3.3,
        ceiling=64254.0,
    )


@dataclass
class CertificationNoticeDesk:
    """Moves certification notices through their life cycle and keeps a journal of what it did."""

    store: CertificationNoticeStore
    validator: CertificationNoticeValidator
    clock: Clock
    journal: list[str]
    engine: CertificationNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_certification_notice_desk(
    store: CertificationNoticeStore,
    clock: Clock,
    flags: Registry,
) -> CertificationNoticeDesk:
    return CertificationNoticeDesk(
        store=store,
        validator=default_certification_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_notice_engine(flags),
    )


def certification_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65995.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65995.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_certification_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
