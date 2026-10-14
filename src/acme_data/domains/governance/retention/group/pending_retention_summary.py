"""Pending retention summaries: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.manifests.masking_rule_template import (
    MaskingRuleTemplate,
    classify_masking_rule_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingRetentionSummaryStatus(StrEnum):
    """Where a pending retention summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingRetentionSummary:
    """One pending retention summary, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    checksum: str
    freshness_hours: int
    window_days: int
    floor_value: float
    channel: str
    phone: str
    contact_email: str
    status: PendingRetentionSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRetentionSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingRetentionSummaryStatus) -> bool:
        match self.status:
            case PendingRetentionSummaryStatus.REQUESTED:
                return next_ == PendingRetentionSummaryStatus.GRANTED or next_ == PendingRetentionSummaryStatus.REVOKED
            case PendingRetentionSummaryStatus.GRANTED:
                match next_:
                    case PendingRetentionSummaryStatus.REVOKED | PendingRetentionSummaryStatus.EXPIRED:
                        return True
                return False
            case PendingRetentionSummaryStatus.REVOKED:
                match next_:
                    case PendingRetentionSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRetentionSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending retention summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) * float(self.freshness_hours), 2)

    def copy(self) -> PendingRetentionSummary:
        return PendingRetentionSummary(
            code=self.code,
            label=self.label,
            archived=self.archived,
            checksum=self.checksum,
            freshness_hours=self.freshness_hours,
            window_days=self.window_days,
            floor_value=self.floor_value,
            channel=self.channel,
            phone=self.phone,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_retention_summary(code: str, label: str) -> PendingRetentionSummary:
    """Starts a pending retention summary in status requested."""
    return PendingRetentionSummary(
        code=code,
        label=label,
        archived=False,
        checksum="",
        freshness_hours=0,
        window_days=0,
        floor_value=0.0,
        channel="",
        phone="",
        contact_email="",
        status=PendingRetentionSummaryStatus.REQUESTED,
    )


class PendingRetentionSummaryRule(Protocol):
    """A rule a pending retention summary must pass. Check returns its problems, or none."""

    def check(self, item: PendingRetentionSummary) -> list[str]: ...


@dataclass
class PendingRetentionSummaryRequiredCodeRule:
    message: str

    def check(self, item: PendingRetentionSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRetentionSummaryChannelLengthRule:
    max_length: int

    def check(self, item: PendingRetentionSummary) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRetentionSummaryRequiredLabelRule:
    message: str

    def check(self, item: PendingRetentionSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRetentionSummaryFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PendingRetentionSummary) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class PendingRetentionSummaryRequiredChannelRule:
    message: str

    def check(self, item: PendingRetentionSummary) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRetentionSummaryValidator:
    """Runs every rule of a pending retention summary."""

    rules: list[PendingRetentionSummaryRule]

    def validate(self, item: PendingRetentionSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingRetentionSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRetentionSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_retention_summary_validator() -> PendingRetentionSummaryValidator:
    return PendingRetentionSummaryValidator(
        rules=[PendingRetentionSummaryRequiredCodeRule(message="pending retention summary needs this field"), PendingRetentionSummaryChannelLengthRule(max_length=16), PendingRetentionSummaryRequiredLabelRule(message="pending retention summary needs an entry"), PendingRetentionSummaryFloorValueRangeRule(min=1.9, max=298.2), PendingRetentionSummaryRequiredChannelRule(message="pending retention summary needs this field")],
    )


class PendingRetentionSummaryStore(Protocol):
    """Keeps pending retention summaries by code."""

    def find(self, code: str) -> PendingRetentionSummary | None: ...

    def save(self, item: PendingRetentionSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRetentionSummary]: ...


@dataclass
class MemoryPendingRetentionSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRetentionSummary]
    order: list[str]

    def find(self, code: str) -> PendingRetentionSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRetentionSummary) -> None:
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

    def list(self) -> list[PendingRetentionSummary]:
        out: list[PendingRetentionSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_retention_summary_store() -> PendingRetentionSummaryStore:
    return MemoryPendingRetentionSummaryStore(items={}, order=[])


@dataclass
class CachedPendingRetentionSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRetentionSummaryStore
    entries: dict[str, PendingRetentionSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRetentionSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRetentionSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRetentionSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRetentionSummary]:
        return self.inner.list()


def new_cached_pending_retention_summary_store(
    inner: MemoryPendingRetentionSummaryStore,
    ttl: int,
    clock: Clock,
) -> PendingRetentionSummaryStore:
    return CachedPendingRetentionSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRetentionSummaryQuery:
    """Selects pending retention summaries. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRetentionSummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRetentionSummary]) -> list[PendingRetentionSummary]:
        matched: list[PendingRetentionSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_retention_summaries(
    store: PendingRetentionSummaryStore,
    query: PendingRetentionSummaryQuery,
) -> list[PendingRetentionSummary]:
    return query.apply(store.list())


class PendingRetentionSummaryStep(Protocol):
    """One step of the pending retention summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingRetentionSummary, value: float) -> float: ...


@dataclass
class PercentPendingRetentionSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingRetentionSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelPendingRetentionSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingRetentionSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingRetentionSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingRetentionSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingRetentionSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingRetentionSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingRetentionSummaryEngine:
    """Runs the pending retention summary steps in order and keeps a trace of each."""

    steps: list[PendingRetentionSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingRetentionSummary) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[PendingRetentionSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_retention_summary_engine() -> PendingRetentionSummaryEngine:
    return PendingRetentionSummaryEngine(
        steps=[PercentPendingRetentionSummaryAdjuster(percent=-5.3), ChannelPendingRetentionSummaryAdjuster(factors={"south": 0.73}), RoundingPendingRetentionSummaryAdjuster(step=0.05), CapPendingRetentionSummaryAdjuster(cap=42994.0)],
        trace=[],
        floor=2.7,
        ceiling=79666.4,
    )


@dataclass
class PendingRetentionSummaryReport:
    """Totals of pending retention summaries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_pending_retention_summary_report(
    title: str,
    items: list[PendingRetentionSummary],
    clock: Clock,
) -> PendingRetentionSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingRetentionSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingRetentionSummaryManager:
    """Moves pending retention summaries through their life cycle and keeps a journal of what it did."""

    store: PendingRetentionSummaryStore
    validator: PendingRetentionSummaryValidator
    clock: Clock
    journal: list[str]
    engine: PendingRetentionSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRetentionSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRetentionSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention summary {code} not found")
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


def new_pending_retention_summary_manager(
    store: PendingRetentionSummaryStore,
    clock: Clock,
) -> PendingRetentionSummaryManager:
    return PendingRetentionSummaryManager(
        store=store,
        validator=default_pending_retention_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_retention_summary_engine(),
    )


def merge_pending_retention_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_retention_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_masking_rule_templates_for_summary(items: list[MaskingRuleTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_pending_retention_summaries_from_template(
    items: list[MaskingRuleTemplate],
) -> list[PendingRetentionSummary]:
    out: list[PendingRetentionSummary] = []
    for item in items:
        derived = new_pending_retention_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_pending_retention_summary(item: PendingRetentionSummary) -> str:
    return classify_masking_rule_template(item.adjusted_value())
