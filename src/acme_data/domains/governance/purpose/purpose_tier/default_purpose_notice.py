"""Default purpose notices: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultPurposeNoticeStatus(StrEnum):
    """Where a default purpose notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultPurposeNotice:
    """A default purpose notice. Its code is unique within a tenant."""

    code: str
    name: str
    attributes: dict[str, str]
    phone: str
    tags: list[str]
    quantity: int
    status: DefaultPurposeNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPurposeNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultPurposeNoticeStatus) -> bool:
        match self.status:
            case DefaultPurposeNoticeStatus.REQUESTED:
                match next_:
                    case DefaultPurposeNoticeStatus.REVOKED | DefaultPurposeNoticeStatus.EXPIRED:
                        return True
                return False
            case DefaultPurposeNoticeStatus.GRANTED:
                match next_:
                    case DefaultPurposeNoticeStatus.REVOKED | DefaultPurposeNoticeStatus.EXPIRED:
                        return True
                return False
            case DefaultPurposeNoticeStatus.REVOKED:
                return next_ == DefaultPurposeNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultPurposeNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default purpose notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default purpose notice'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DefaultPurposeNotice:
        return DefaultPurposeNotice(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            phone=self.phone,
            tags=self.tags,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_purpose_notice(code: str, name: str) -> DefaultPurposeNotice:
    """Starts a default purpose notice in status requested."""
    return DefaultPurposeNotice(
        code=code,
        name=name,
        attributes={},
        phone="",
        tags=[],
        quantity=0,
        status=DefaultPurposeNoticeStatus.REQUESTED,
    )


class DefaultPurposeNoticeRule(Protocol):
    """A rule a default purpose notice must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPurposeNotice) -> list[str]: ...


@dataclass
class DefaultPurposeNoticeRequiredPhoneRule:
    message: str

    def check(self, item: DefaultPurposeNotice) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposeNoticeCodePrefixRule:
    prefix: str

    def check(self, item: DefaultPurposeNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultPurposeNoticeAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultPurposeNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class DefaultPurposeNoticeRequiredNameRule:
    message: str

    def check(self, item: DefaultPurposeNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposeNoticeCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPurposeNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposeNoticeValidator:
    """Runs every rule of a default purpose notice."""

    rules: list[DefaultPurposeNoticeRule]

    def validate(self, item: DefaultPurposeNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultPurposeNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPurposeNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_purpose_notice_validator() -> DefaultPurposeNoticeValidator:
    return DefaultPurposeNoticeValidator(
        rules=[DefaultPurposeNoticeRequiredPhoneRule(message="default purpose notice needs a value"), DefaultPurposeNoticeCodePrefixRule(prefix="X"), DefaultPurposeNoticeAllowedNameRule(allowed=["strict", "weighted"]), DefaultPurposeNoticeRequiredNameRule(message="default purpose notice needs an entry"), DefaultPurposeNoticeCodeLengthRule(max_length=80)],
    )


class DefaultPurposeNoticeStore(Protocol):
    """Keeps default purpose notices by code."""

    def find(self, code: str) -> DefaultPurposeNotice | None: ...

    def save(self, item: DefaultPurposeNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPurposeNotice]: ...


@dataclass
class MemoryDefaultPurposeNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPurposeNotice]
    order: list[str]

    def find(self, code: str) -> DefaultPurposeNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPurposeNotice) -> None:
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

    def list(self) -> list[DefaultPurposeNotice]:
        out: list[DefaultPurposeNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_purpose_notice_store() -> DefaultPurposeNoticeStore:
    return MemoryDefaultPurposeNoticeStore(items={}, order=[])


@dataclass
class CachedDefaultPurposeNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPurposeNoticeStore
    entries: dict[str, DefaultPurposeNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPurposeNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPurposeNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPurposeNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPurposeNotice]:
        return self.inner.list()


def new_cached_default_purpose_notice_store(
    inner: MemoryDefaultPurposeNoticeStore,
    ttl: int,
    clock: Clock,
) -> DefaultPurposeNoticeStore:
    return CachedDefaultPurposeNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPurposeNoticeQuery:
    """Selects default purpose notices. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPurposeNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPurposeNotice]) -> list[DefaultPurposeNotice]:
        matched: list[DefaultPurposeNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_purpose_notices(
    store: DefaultPurposeNoticeStore,
    query: DefaultPurposeNoticeQuery,
) -> list[DefaultPurposeNotice]:
    return query.apply(store.list())


class DefaultPurposeNoticeModifier(Protocol):
    """One step of the default purpose notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPurposeNotice, value: float) -> float: ...


@dataclass
class TieredDefaultPurposeNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultPurposeNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultPurposeNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultPurposeNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultPurposeNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultPurposeNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultPurposeNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultPurposeNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultPurposeNoticeEngine:
    """Runs the default purpose notice steps in order and keeps a trace of each."""

    steps: list[DefaultPurposeNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultPurposeNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultPurposeNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_purpose_notice_engine(flags: Registry) -> DefaultPurposeNoticeEngine:
    return DefaultPurposeNoticeEngine(
        steps=[TieredDefaultPurposeNoticeAdjuster(bounds=[2993.0, 4724.0, 7663.0], rates=[0.8, 1.12, 0.83]), FlaggedDefaultPurposeNoticeAdjuster(flags=flags, flag="default-purpose-notice-lenient", percent=-2.9), RoundingDefaultPurposeNoticeAdjuster(step=0.25), PercentDefaultPurposeNoticeAdjuster(percent=-10.4)],
        trace=[],
        floor=2.0,
        ceiling=11928.0,
    )


@dataclass
class DefaultPurposeNoticeReport:
    """Totals of default purpose notices by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_purpose_notice_report(
    title: str,
    items: list[DefaultPurposeNotice],
    clock: Clock,
) -> DefaultPurposeNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultPurposeNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_purpose_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_purpose_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_purpose_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-purpose-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
