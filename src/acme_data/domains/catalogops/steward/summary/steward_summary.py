"""Steward summaries: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.segment.steward_segment import steward_segment_bucket
from acme_data.domains.catalogops.steward.segment.steward_template import StewardTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StewardSummaryStatus(StrEnum):
    """Where a steward summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StewardSummary:
    """A steward summary. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    tags: list[str]
    discount: float
    region: str
    status: StewardSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StewardSummaryStatus) -> bool:
        match self.status:
            case StewardSummaryStatus.NEW:
                return next_ == StewardSummaryStatus.RUNNING or next_ == StewardSummaryStatus.FAILED
            case StewardSummaryStatus.QUEUED:
                return next_ == StewardSummaryStatus.FAILED
            case StewardSummaryStatus.RUNNING:
                return next_ == StewardSummaryStatus.FAILED
            case StewardSummaryStatus.DONE:
                match next_:
                    case StewardSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward summary'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> StewardSummary:
        return StewardSummary(
            code=self.code,
            title=self.title,
            visible=self.visible,
            tags=self.tags,
            discount=self.discount,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_steward_summary(code: str, title: str) -> StewardSummary:
    """Starts a steward summary in status new."""
    return StewardSummary(
        code=code,
        title=title,
        visible=False,
        tags=[],
        discount=0.0,
        region="",
        status=StewardSummaryStatus.NEW,
    )


class StewardSummaryRule(Protocol):
    """A rule a steward summary must pass. Check returns its problems, or none."""

    def check(self, item: StewardSummary) -> list[str]: ...


@dataclass
class StewardSummaryRequiredCodeRule:
    message: str

    def check(self, item: StewardSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardSummaryRequiredTitleRule:
    message: str

    def check(self, item: StewardSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardSummaryDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StewardSummary) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardSummaryCodePrefixRule:
    prefix: str

    def check(self, item: StewardSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardSummaryValidator:
    """Runs every rule of a steward summary."""

    rules: list[StewardSummaryRule]

    def validate(self, item: StewardSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_summary_validator() -> StewardSummaryValidator:
    return StewardSummaryValidator(
        rules=[StewardSummaryRequiredCodeRule(message="steward summary needs an entry"), StewardSummaryRequiredTitleRule(message="steward summary needs this field"), StewardSummaryDiscountRangeRule(min=3.4, max=1998.3), StewardSummaryCodePrefixRule(prefix="REF")],
    )


class StewardSummaryStore(Protocol):
    """Keeps steward summaries by code."""

    def find(self, code: str) -> StewardSummary | None: ...

    def save(self, item: StewardSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardSummary]: ...


@dataclass
class MemoryStewardSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardSummary]
    order: list[str]

    def find(self, code: str) -> StewardSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardSummary) -> None:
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

    def list(self) -> list[StewardSummary]:
        out: list[StewardSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_summary_store() -> StewardSummaryStore:
    return MemoryStewardSummaryStore(items={}, order=[])


@dataclass
class CachedStewardSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardSummaryStore
    entries: dict[str, StewardSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardSummary]:
        return self.inner.list()


def new_cached_steward_summary_store(
    inner: MemoryStewardSummaryStore,
    ttl: int,
    clock: Clock,
) -> StewardSummaryStore:
    return CachedStewardSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardSummaryQuery:
    """Selects steward summaries. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardSummary]) -> list[StewardSummary]:
        matched: list[StewardSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_summaries(store: StewardSummaryStore, query: StewardSummaryQuery) -> list[StewardSummary]:
    return query.apply(store.list())


class StewardSummaryStep(Protocol):
    """One step of the steward summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardSummary, value: float) -> float: ...


@dataclass
class FlaggedStewardSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStewardSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStewardSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStewardSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStewardSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardSummaryEngine:
    """Runs the steward summary steps in order and keeps a trace of each."""

    steps: list[StewardSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StewardSummary) -> float:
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

    def evaluate_all(self, items: list[StewardSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_steward_summary_engine(flags: Registry) -> StewardSummaryEngine:
    return StewardSummaryEngine(
        steps=[FlaggedStewardSummaryAdjuster(flags=flags, flag="steward-summary-adaptive", percent=-6.3), TieredStewardSummaryAdjuster(bounds=[199.0, 2892.0, 8425.0], rates=[1.03, 1.01, 0.88]), PercentStewardSummaryAdjuster(percent=-0.7), MinimumStewardSummaryAdjuster(minimum=27.1), CapStewardSummaryAdjuster(cap=46600.0), RoundingStewardSummaryAdjuster(step=5.0)],
        trace=[],
        floor=1.9,
        ceiling=86533.5,
    )


@dataclass
class StewardSummaryView:
    """How screens and exports show a steward summary."""

    code_text: str
    title: str
    visible: str
    discount_text: str
    region_text: str
    status_label: str


def to_steward_summary_view(item: StewardSummary) -> StewardSummaryView:
    return StewardSummaryView(
        code_text=item.code,
        title=item.title,
        visible=f"{item.visible}",
        discount_text=format(item.discount, ".2f"),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_steward_summary_views(items: list[StewardSummary]) -> list[StewardSummaryView]:
    views: list[StewardSummaryView] = []
    for item in items:
        views.append(to_steward_summary_view(item))
    return views


def sum_steward_summary_view(view: StewardSummaryView) -> float:
    parsed_discount = float(view.discount_text)
    return parsed_discount


@dataclass
class StewardSummaryCoordinator:
    """Moves steward summaries through their life cycle and keeps a journal of what it did."""

    store: StewardSummaryStore
    validator: StewardSummaryValidator
    clock: Clock
    journal: list[str]
    engine: StewardSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward summary {code} not found")
        result = self.engine.price(item)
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


def new_steward_summary_coordinator(
    store: StewardSummaryStore,
    clock: Clock,
    flags: Registry,
) -> StewardSummaryCoordinator:
    return StewardSummaryCoordinator(
        store=store,
        validator=default_steward_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_summary_engine(flags),
    )


def steward_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_steward_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_steward_templates_for_summary(items: list[StewardTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_steward_summaries_from_template(items: list[StewardTemplate]) -> list[StewardSummary]:
    out: list[StewardSummary] = []
    for item in items:
        derived = new_steward_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_steward_summary(item: StewardSummary) -> str:
    return steward_segment_bucket(item.measured_value())
