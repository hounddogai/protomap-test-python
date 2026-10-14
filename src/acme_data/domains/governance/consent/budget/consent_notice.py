"""Consent notices: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ConsentNoticeStatus(StrEnum):
    """Where a consent notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsentNotice:
    """A consent notice. Its code is unique within a tenant."""

    code: str
    name: str
    contact_email: str
    minimum: float
    amount: float
    threshold: float
    ceiling: float
    status: ConsentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsentNoticeStatus) -> bool:
        match self.status:
            case ConsentNoticeStatus.OPEN:
                return next_ == ConsentNoticeStatus.RESOLVED or next_ == ConsentNoticeStatus.REOPENED
            case ConsentNoticeStatus.IN_REVIEW:
                return next_ == ConsentNoticeStatus.ARCHIVED
            case ConsentNoticeStatus.RESOLVED:
                match next_:
                    case ConsentNoticeStatus.REOPENED | ConsentNoticeStatus.ARCHIVED:
                        return True
                return False
            case ConsentNoticeStatus.REOPENED:
                match next_:
                    case ConsentNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consent notice'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.ceiling * self.amount, 2)

    def copy(self) -> ConsentNotice:
        return ConsentNotice(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            minimum=self.minimum,
            amount=self.amount,
            threshold=self.threshold,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_notice(code: str, name: str) -> ConsentNotice:
    """Starts a consent notice in status open."""
    return ConsentNotice(
        code=code,
        name=name,
        contact_email="",
        minimum=0.0,
        amount=0.0,
        threshold=0.0,
        ceiling=0.0,
        status=ConsentNoticeStatus.OPEN,
    )


class ConsentNoticeRule(Protocol):
    """A rule a consent notice must pass. Check returns its problems, or none."""

    def check(self, item: ConsentNotice) -> list[str]: ...


@dataclass
class ConsentNoticeNameLengthRule:
    max_length: int

    def check(self, item: ConsentNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentNoticeCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ConsentNotice) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ConsentNoticeMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ConsentNotice) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ConsentNoticeRequiredContactEmailRule:
    message: str

    def check(self, item: ConsentNotice) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ConsentNoticeValidator:
    """Runs every rule of a consent notice."""

    rules: list[ConsentNoticeRule]

    def validate(self, item: ConsentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_notice_validator() -> ConsentNoticeValidator:
    return ConsentNoticeValidator(
        rules=[ConsentNoticeNameLengthRule(max_length=80), ConsentNoticeCeilingRangeRule(min=0.5, max=1353.7), ConsentNoticeMinimumRangeRule(min=0.2, max=441.9), ConsentNoticeRequiredContactEmailRule(message="consent notice needs a value"), ConsentNoticeAllowedCodeRule(allowed=["scheduled", "weighted"])],
    )


class ConsentNoticeStore(Protocol):
    """Keeps consent notices by code."""

    def find(self, code: str) -> ConsentNotice | None: ...

    def save(self, item: ConsentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentNotice]: ...


@dataclass
class MemoryConsentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentNotice]
    order: list[str]

    def find(self, code: str) -> ConsentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentNotice) -> None:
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

    def list(self) -> list[ConsentNotice]:
        out: list[ConsentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_notice_store() -> ConsentNoticeStore:
    return MemoryConsentNoticeStore(items={}, order=[])


@dataclass
class CachedConsentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentNoticeStore
    entries: dict[str, ConsentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentNotice]:
        return self.inner.list()


def new_cached_consent_notice_store(inner: MemoryConsentNoticeStore, ttl: int, clock: Clock) -> ConsentNoticeStore:
    return CachedConsentNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentNoticeQuery:
    """Selects consent notices. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentNotice]) -> list[ConsentNotice]:
        matched: list[ConsentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_notices(store: ConsentNoticeStore, query: ConsentNoticeQuery) -> list[ConsentNotice]:
    return query.apply(store.list())


class ConsentNoticeStep(Protocol):
    """One step of the consent notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentNotice, value: float) -> float: ...


@dataclass
class NameConsentNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConsentNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentConsentNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapConsentNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsentNoticeCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ConsentNotice, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class ConsentNoticeEngine:
    """Runs the consent notice steps in order and keeps a trace of each."""

    steps: list[ConsentNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentNotice) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_notice_engine() -> ConsentNoticeEngine:
    return ConsentNoticeEngine(
        steps=[NameConsentNoticeAdjuster(factors={"south": 0.96, "north": 1.14}), PercentConsentNoticeAdjuster(percent=5.1), CapConsentNoticeAdjuster(cap=27600.0), ConsentNoticeCeilingOffsetAdjuster(weight=1.67)],
        trace=[],
        floor=2.1,
        ceiling=47886.7,
    )


@dataclass
class ConsentNoticeView:
    """How screens and exports show a consent notice."""

    code: str
    name_text: str
    contact_email: str
    minimum_text: str
    amount: str
    threshold: str
    ceiling: str
    status_label: str


def to_consent_notice_view(item: ConsentNotice) -> ConsentNoticeView:
    return ConsentNoticeView(
        code=truncate(item.code, 80),
        name_text=item.name,
        contact_email=item.contact_email,
        minimum_text=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        threshold=format(item.threshold, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_notice_views(items: list[ConsentNotice]) -> list[ConsentNoticeView]:
    views: list[ConsentNoticeView] = []
    for item in items:
        views.append(to_consent_notice_view(item))
    return views


def sum_consent_notice_view(view: ConsentNoticeView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    return parsed_minimum + parsed_amount + parsed_threshold


def consent_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_consent_notice_code(code: str) -> str:
    """Puts a consent notice code in its canonical CN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CN-"):
        return clean
    return f"CN-{clean.replace(' ', '-')}"
