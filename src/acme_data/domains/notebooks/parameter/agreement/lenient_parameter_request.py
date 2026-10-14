"""Lenient parameter requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientParameterRequestStatus(StrEnum):
    """Where a lenient parameter request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientParameterRequest:
    """One lenient parameter request, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    created_at: int
    pinned: bool
    locale: str
    priority: int
    owner_id: str
    partition: str
    status: LenientParameterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientParameterRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientParameterRequestStatus) -> bool:
        match self.status:
            case LenientParameterRequestStatus.OPEN:
                match next_:
                    case LenientParameterRequestStatus.IN_REVIEW | LenientParameterRequestStatus.REOPENED:
                        return True
                return False
            case LenientParameterRequestStatus.IN_REVIEW:
                match next_:
                    case LenientParameterRequestStatus.RESOLVED:
                        return True
                return False
            case LenientParameterRequestStatus.RESOLVED:
                return next_ == LenientParameterRequestStatus.REOPENED
            case LenientParameterRequestStatus.REOPENED:
                return next_ == LenientParameterRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientParameterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient parameter request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient parameter request'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.priority) * float(self.created_at), 2)

    def copy(self) -> LenientParameterRequest:
        return LenientParameterRequest(
            code=self.code,
            title=self.title,
            currency=self.currency,
            created_at=self.created_at,
            pinned=self.pinned,
            locale=self.locale,
            priority=self.priority,
            owner_id=self.owner_id,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_parameter_request(code: str, title: str) -> LenientParameterRequest:
    """Starts a lenient parameter request in status open."""
    return LenientParameterRequest(
        code=code,
        title=title,
        currency="",
        created_at=0,
        pinned=False,
        locale="",
        priority=0,
        owner_id="",
        partition="",
        status=LenientParameterRequestStatus.OPEN,
    )


class LenientParameterRequestRule(Protocol):
    """A rule a lenient parameter request must pass. Check returns its problems, or none."""

    def check(self, item: LenientParameterRequest) -> list[str]: ...


@dataclass
class LenientParameterRequestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientParameterRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class LenientParameterRequestLocaleLengthRule:
    max_length: int

    def check(self, item: LenientParameterRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientParameterRequestTitleLengthRule:
    max_length: int

    def check(self, item: LenientParameterRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientParameterRequestCodePrefixRule:
    prefix: str

    def check(self, item: LenientParameterRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientParameterRequestValidator:
    """Runs every rule of a lenient parameter request."""

    rules: list[LenientParameterRequestRule]

    def validate(self, item: LenientParameterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientParameterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientParameterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_parameter_request_validator() -> LenientParameterRequestValidator:
    return LenientParameterRequestValidator(
        rules=[LenientParameterRequestAllowedTitleRule(allowed=["batched"]), LenientParameterRequestLocaleLengthRule(max_length=64), LenientParameterRequestTitleLengthRule(max_length=86400), LenientParameterRequestCodePrefixRule(prefix="Q")],
    )


class LenientParameterRequestStore(Protocol):
    """Keeps lenient parameter requests by code."""

    def find(self, code: str) -> LenientParameterRequest | None: ...

    def save(self, item: LenientParameterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientParameterRequest]: ...


@dataclass
class MemoryLenientParameterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientParameterRequest]
    order: list[str]

    def find(self, code: str) -> LenientParameterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientParameterRequest) -> None:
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

    def list(self) -> list[LenientParameterRequest]:
        out: list[LenientParameterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_parameter_request_store() -> LenientParameterRequestStore:
    return MemoryLenientParameterRequestStore(items={}, order=[])


@dataclass
class CachedLenientParameterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientParameterRequestStore
    entries: dict[str, LenientParameterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientParameterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientParameterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientParameterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientParameterRequest]:
        return self.inner.list()


def new_cached_lenient_parameter_request_store(
    inner: MemoryLenientParameterRequestStore,
    ttl: int,
    clock: Clock,
) -> LenientParameterRequestStore:
    return CachedLenientParameterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientParameterRequestQuery:
    """Selects lenient parameter requests. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientParameterRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientParameterRequest]) -> list[LenientParameterRequest]:
        matched: list[LenientParameterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_parameter_requests(
    store: LenientParameterRequestStore,
    query: LenientParameterRequestQuery,
) -> list[LenientParameterRequest]:
    return query.apply(store.list())


class LenientParameterRequestAdjuster(Protocol):
    """One step of the lenient parameter request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientParameterRequest, value: float) -> float: ...


@dataclass
class CapLenientParameterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientParameterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientParameterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientParameterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientParameterRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientParameterRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientParameterRequestPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: LenientParameterRequest, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredLenientParameterRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientParameterRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientParameterRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientParameterRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientParameterRequestEngine:
    """Runs the lenient parameter request steps in order and keeps a trace of each."""

    steps: list[LenientParameterRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientParameterRequest) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LenientParameterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_parameter_request_engine(flags: Registry) -> LenientParameterRequestEngine:
    return LenientParameterRequestEngine(
        steps=[CapLenientParameterRequestAdjuster(cap=17424.0), RoundingLenientParameterRequestAdjuster(step=5.0), MinimumLenientParameterRequestAdjuster(minimum=25.0), LenientParameterRequestPriorityOffsetAdjuster(weight=0.32), TieredLenientParameterRequestAdjuster(bounds=[2825.0, 6250.0, 6675.0], rates=[1.1, 0.9, 0.98]), FlaggedLenientParameterRequestAdjuster(flags=flags, flag="lenient-parameter-request-seasonal", percent=4.5)],
        trace=[],
        floor=2.5,
        ceiling=66770.1,
    )


@dataclass
class LenientParameterRequestView:
    """How screens and exports show a lenient parameter request."""

    code: str
    title_text: str
    currency_text: str
    created_at: str
    pinned: str
    locale: str
    priority: str
    owner_id_text: str
    partition: str
    status_label: str


def to_lenient_parameter_request_view(item: LenientParameterRequest) -> LenientParameterRequestView:
    return LenientParameterRequestView(
        code=item.code,
        title_text=item.title,
        currency_text=item.currency,
        created_at=str(item.created_at),
        pinned=f"{item.pinned}",
        locale=truncate(item.locale, 64),
        priority=str(item.priority),
        owner_id_text=item.owner_id,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_parameter_request_views(items: list[LenientParameterRequest]) -> list[LenientParameterRequestView]:
    views: list[LenientParameterRequestView] = []
    for item in items:
        views.append(to_lenient_parameter_request_view(item))
    return views


def sum_lenient_parameter_request_view(view: LenientParameterRequestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_priority = int(view.priority)
    return float(parsed_created_at) + float(parsed_priority)


@dataclass
class LenientParameterRequestReport:
    """Totals of lenient parameter requests by locale."""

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


def build_lenient_parameter_request_report(
    title: str,
    items: list[LenientParameterRequest],
    clock: Clock,
) -> LenientParameterRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientParameterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientParameterRequestDesk:
    """Moves lenient parameter requests through their life cycle and keeps a journal of what it did."""

    store: LenientParameterRequestStore
    validator: LenientParameterRequestValidator
    clock: Clock
    journal: list[str]
    engine: LenientParameterRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter request {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientParameterRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientParameterRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter request {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_parameter_request_desk(
    store: LenientParameterRequestStore,
    clock: Clock,
    flags: Registry,
) -> LenientParameterRequestDesk:
    return LenientParameterRequestDesk(
        store=store,
        validator=default_lenient_parameter_request_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_parameter_request_engine(flags),
    )


def merge_lenient_parameter_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_parameter_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53536.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53536.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_lenient_parameter_request_code(code: str) -> str:
    """Puts a lenient parameter request code in its canonical LPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPR-"):
        return clean
    return f"LPR-{clean.replace(' ', '-')}"
