"""Access request notices: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AccessRequestNoticeStatus(StrEnum):
    """Where a access request notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AccessRequestNotice:
    """One access request notice, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    ratio: float
    budget: float
    ceiling: float
    threshold: float
    score: float
    sample_rate: float
    rate: float
    status: AccessRequestNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AccessRequestNoticeStatus) -> bool:
        match self.status:
            case AccessRequestNoticeStatus.PROPOSED:
                match next_:
                    case AccessRequestNoticeStatus.REJECTED | AccessRequestNoticeStatus.WITHDRAWN:
                        return True
                return False
            case AccessRequestNoticeStatus.APPROVED:
                match next_:
                    case AccessRequestNoticeStatus.REJECTED | AccessRequestNoticeStatus.WITHDRAWN:
                        return True
                return False
            case AccessRequestNoticeStatus.REJECTED:
                return next_ == AccessRequestNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: AccessRequestNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'access request notice'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.score - self.rate, 2)

    def copy(self) -> AccessRequestNotice:
        return AccessRequestNotice(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            ratio=self.ratio,
            budget=self.budget,
            ceiling=self.ceiling,
            threshold=self.threshold,
            score=self.score,
            sample_rate=self.sample_rate,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_access_request_notice(code: str, name: str) -> AccessRequestNotice:
    """Starts a access request notice in status proposed."""
    return AccessRequestNotice(
        code=code,
        name=name,
        watermark=0,
        ratio=0.0,
        budget=0.0,
        ceiling=0.0,
        threshold=0.0,
        score=0.0,
        sample_rate=0.0,
        rate=0.0,
        status=AccessRequestNoticeStatus.PROPOSED,
    )


class AccessRequestNoticeStore(Protocol):
    """Keeps access request notices by code."""

    def find(self, code: str) -> AccessRequestNotice | None: ...

    def save(self, item: AccessRequestNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestNotice]: ...


@dataclass
class MemoryAccessRequestNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestNotice]
    order: list[str]

    def find(self, code: str) -> AccessRequestNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestNotice) -> None:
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

    def list(self) -> list[AccessRequestNotice]:
        out: list[AccessRequestNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_notice_store() -> AccessRequestNoticeStore:
    return MemoryAccessRequestNoticeStore(items={}, order=[])


@dataclass
class CachedAccessRequestNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestNoticeStore
    entries: dict[str, AccessRequestNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestNotice]:
        return self.inner.list()


def new_cached_access_request_notice_store(
    inner: MemoryAccessRequestNoticeStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestNoticeStore:
    return CachedAccessRequestNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestNoticeQuery:
    """Selects access request notices. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestNotice]) -> list[AccessRequestNotice]:
        matched: list[AccessRequestNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_notices(
    store: AccessRequestNoticeStore,
    query: AccessRequestNoticeQuery,
) -> list[AccessRequestNotice]:
    return query.apply(store.list())


class AccessRequestNoticeFactor(Protocol):
    """One step of the access request notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestNotice, value: float) -> float: ...


@dataclass
class NameAccessRequestNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AccessRequestNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AccessRequestNoticeWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: AccessRequestNotice, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class MinimumAccessRequestNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAccessRequestNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAccessRequestNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AccessRequestNoticeEngine:
    """Runs the access request notice steps in order and keeps a trace of each."""

    steps: list[AccessRequestNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AccessRequestNotice) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[AccessRequestNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_access_request_notice_engine() -> AccessRequestNoticeEngine:
    return AccessRequestNoticeEngine(
        steps=[NameAccessRequestNoticeAdjuster(factors={"north": 0.92, "online": 1.33, "south": 1.36}), AccessRequestNoticeWatermarkOffsetAdjuster(weight=0.07), MinimumAccessRequestNoticeAdjuster(minimum=32.0), TieredAccessRequestNoticeAdjuster(bounds=[638.0, 8142.0, 9921.0], rates=[0.9, 1.08, 0.88]), CapAccessRequestNoticeAdjuster(cap=29139.0)],
        trace=[],
        floor=0.7,
        ceiling=11793.3,
    )


@dataclass
class AccessRequestNoticeView:
    """How screens and exports show a access request notice."""

    code_text: str
    name: str
    watermark: str
    ratio_text: str
    budget: str
    ceiling: str
    threshold_text: str
    score: str
    sample_rate_text: str
    rate: str
    status_label: str


def to_access_request_notice_view(item: AccessRequestNotice) -> AccessRequestNoticeView:
    return AccessRequestNoticeView(
        code_text=item.code,
        name=truncate(item.name, 120),
        watermark=str(item.watermark),
        ratio_text=format(item.ratio, ".2f"),
        budget=format(item.budget, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_notice_views(items: list[AccessRequestNotice]) -> list[AccessRequestNoticeView]:
    views: list[AccessRequestNoticeView] = []
    for item in items:
        views.append(to_access_request_notice_view(item))
    return views


def sum_access_request_notice_view(view: AccessRequestNoticeView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_ratio = float(view.ratio_text)
    parsed_budget = float(view.budget)
    return float(parsed_watermark) + parsed_ratio + parsed_budget


def merge_access_request_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_access_request_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def access_request_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4468.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4468.0:
            break
        spent += amount
        accepted += 1
    return accepted
