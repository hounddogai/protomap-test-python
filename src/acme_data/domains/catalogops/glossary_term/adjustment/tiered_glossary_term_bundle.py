"""Tiered glossary term bundles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TieredGlossaryTermBundleStatus(StrEnum):
    """Where a tiered glossary term bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredGlossaryTermBundle:
    """One tiered glossary term bundle, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    amount: float
    threshold: float
    version: int
    batch_size: int
    pinned: bool
    ends_at: int
    cost: float
    status: TieredGlossaryTermBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGlossaryTermBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredGlossaryTermBundleStatus) -> bool:
        match self.status:
            case TieredGlossaryTermBundleStatus.REQUESTED:
                match next_:
                    case TieredGlossaryTermBundleStatus.EXPIRED:
                        return True
                return False
            case TieredGlossaryTermBundleStatus.GRANTED:
                match next_:
                    case TieredGlossaryTermBundleStatus.EXPIRED:
                        return True
                return False
            case TieredGlossaryTermBundleStatus.REVOKED:
                match next_:
                    case TieredGlossaryTermBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredGlossaryTermBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered glossary term bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'tiered glossary term bundle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.amount - self.threshold, 2)

    def copy(self) -> TieredGlossaryTermBundle:
        return TieredGlossaryTermBundle(
            code=self.code,
            label=self.label,
            region=self.region,
            amount=self.amount,
            threshold=self.threshold,
            version=self.version,
            batch_size=self.batch_size,
            pinned=self.pinned,
            ends_at=self.ends_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_glossary_term_bundle(code: str, label: str) -> TieredGlossaryTermBundle:
    """Starts a tiered glossary term bundle in status requested."""
    return TieredGlossaryTermBundle(
        code=code,
        label=label,
        region="",
        amount=0.0,
        threshold=0.0,
        version=0,
        batch_size=0,
        pinned=False,
        ends_at=0,
        cost=0.0,
        status=TieredGlossaryTermBundleStatus.REQUESTED,
    )


class TieredGlossaryTermBundleRule(Protocol):
    """A rule a tiered glossary term bundle must pass. Check returns its problems, or none."""

    def check(self, item: TieredGlossaryTermBundle) -> list[str]: ...


@dataclass
class TieredGlossaryTermBundleRequiredCodeRule:
    message: str

    def check(self, item: TieredGlossaryTermBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGlossaryTermBundleLabelLengthRule:
    max_length: int

    def check(self, item: TieredGlossaryTermBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGlossaryTermBundleAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredGlossaryTermBundle) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class TieredGlossaryTermBundleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredGlossaryTermBundle) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredGlossaryTermBundleValidator:
    """Runs every rule of a tiered glossary term bundle."""

    rules: list[TieredGlossaryTermBundleRule]

    def validate(self, item: TieredGlossaryTermBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGlossaryTermBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGlossaryTermBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_glossary_term_bundle_validator() -> TieredGlossaryTermBundleValidator:
    return TieredGlossaryTermBundleValidator(
        rules=[TieredGlossaryTermBundleRequiredCodeRule(message="tiered glossary term bundle needs this field"), TieredGlossaryTermBundleLabelLengthRule(max_length=16), TieredGlossaryTermBundleAmountRangeRule(min=9.9, max=1641.8), TieredGlossaryTermBundleBatchSizeRangeRule(min=80, max=86400)],
    )


class TieredGlossaryTermBundleStore(Protocol):
    """Keeps tiered glossary term bundles by code."""

    def find(self, code: str) -> TieredGlossaryTermBundle | None: ...

    def save(self, item: TieredGlossaryTermBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGlossaryTermBundle]: ...


@dataclass
class MemoryTieredGlossaryTermBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGlossaryTermBundle]
    order: list[str]

    def find(self, code: str) -> TieredGlossaryTermBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGlossaryTermBundle) -> None:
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

    def list(self) -> list[TieredGlossaryTermBundle]:
        out: list[TieredGlossaryTermBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_glossary_term_bundle_store() -> TieredGlossaryTermBundleStore:
    return MemoryTieredGlossaryTermBundleStore(items={}, order=[])


@dataclass
class CachedTieredGlossaryTermBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGlossaryTermBundleStore
    entries: dict[str, TieredGlossaryTermBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGlossaryTermBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGlossaryTermBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGlossaryTermBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGlossaryTermBundle]:
        return self.inner.list()


def new_cached_tiered_glossary_term_bundle_store(
    inner: MemoryTieredGlossaryTermBundleStore,
    ttl: int,
    clock: Clock,
) -> TieredGlossaryTermBundleStore:
    return CachedTieredGlossaryTermBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGlossaryTermBundleQuery:
    """Selects tiered glossary term bundles. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGlossaryTermBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGlossaryTermBundle]) -> list[TieredGlossaryTermBundle]:
        matched: list[TieredGlossaryTermBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_glossary_term_bundles(
    store: TieredGlossaryTermBundleStore,
    query: TieredGlossaryTermBundleQuery,
) -> list[TieredGlossaryTermBundle]:
    return query.apply(store.list())


class TieredGlossaryTermBundleFactor(Protocol):
    """One step of the tiered glossary term bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredGlossaryTermBundle, value: float) -> float: ...


@dataclass
class RoundingTieredGlossaryTermBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredGlossaryTermBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredGlossaryTermBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredGlossaryTermBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlossaryTermBundleBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: TieredGlossaryTermBundle, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TieredGlossaryTermBundleEngine:
    """Runs the tiered glossary term bundle steps in order and keeps a trace of each."""

    steps: list[TieredGlossaryTermBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredGlossaryTermBundle) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredGlossaryTermBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_glossary_term_bundle_engine() -> TieredGlossaryTermBundleEngine:
    return TieredGlossaryTermBundleEngine(
        steps=[RoundingTieredGlossaryTermBundleAdjuster(step=0.25), MinimumTieredGlossaryTermBundleAdjuster(minimum=15.1), TieredGlossaryTermBundleBatchSizeOffsetAdjuster(weight=1.66)],
        trace=[],
        floor=2.0,
        ceiling=58004.3,
    )


@dataclass
class TieredGlossaryTermBundleView:
    """How screens and exports show a tiered glossary term bundle."""

    code_text: str
    label: str
    region: str
    amount: str
    threshold: str
    version_text: str
    batch_size: str
    pinned: str
    ends_at: str
    cost_text: str
    status_label: str


def to_tiered_glossary_term_bundle_view(item: TieredGlossaryTermBundle) -> TieredGlossaryTermBundleView:
    return TieredGlossaryTermBundleView(
        code_text=item.code,
        label=truncate(item.label, 64),
        region=item.region,
        amount=format(item.amount, ".2f"),
        threshold=format(item.threshold, ".2f"),
        version_text=str(item.version),
        batch_size=str(item.batch_size),
        pinned=f"{item.pinned}",
        ends_at=str(item.ends_at),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_glossary_term_bundle_views(
    items: list[TieredGlossaryTermBundle],
) -> list[TieredGlossaryTermBundleView]:
    views: list[TieredGlossaryTermBundleView] = []
    for item in items:
        views.append(to_tiered_glossary_term_bundle_view(item))
    return views


def sum_tiered_glossary_term_bundle_view(view: TieredGlossaryTermBundleView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    parsed_version = int(view.version_text)
    return parsed_amount + parsed_threshold + float(parsed_version)


def tiered_glossary_term_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_glossary_term_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_tiered_glossary_term_bundle_code(code: str) -> str:
    """Puts a tiered glossary term bundle code in its canonical TGTB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGTB-"):
        return clean
    return f"TGTB-{clean.replace(' ', '-')}"
