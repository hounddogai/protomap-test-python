"""Masking rule summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleSummaryStatus(StrEnum):
    """Where a masking rule summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MaskingRuleSummary:
    """One masking rule summary, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    archived: bool
    budget: float
    country: str
    duration_minutes: int
    checksum: str
    watermark: int
    status: MaskingRuleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleSummaryStatus) -> bool:
        match self.status:
            case MaskingRuleSummaryStatus.REQUESTED:
                return next_ == MaskingRuleSummaryStatus.REVOKED
            case MaskingRuleSummaryStatus.GRANTED:
                return next_ == MaskingRuleSummaryStatus.REVOKED or next_ == MaskingRuleSummaryStatus.EXPIRED
            case MaskingRuleSummaryStatus.REVOKED:
                match next_:
                    case MaskingRuleSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.budget * float(self.duration_minutes), 2)

    def copy(self) -> MaskingRuleSummary:
        return MaskingRuleSummary(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            archived=self.archived,
            budget=self.budget,
            country=self.country,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_masking_rule_summary(code: str, label: str) -> MaskingRuleSummary:
    """Starts a masking rule summary in status requested."""
    return MaskingRuleSummary(
        code=code,
        label=label,
        reviewer="",
        archived=False,
        budget=0.0,
        country="",
        duration_minutes=0,
        checksum="",
        watermark=0,
        status=MaskingRuleSummaryStatus.REQUESTED,
    )


class MaskingRuleSummaryRule(Protocol):
    """A rule a masking rule summary must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleSummary) -> list[str]: ...


@dataclass
class MaskingRuleSummaryRequiredCountryRule:
    message: str

    def check(self, item: MaskingRuleSummary) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleSummaryRequiredReviewerRule:
    message: str

    def check(self, item: MaskingRuleSummary) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleSummaryLabelLengthRule:
    max_length: int

    def check(self, item: MaskingRuleSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleSummaryDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleSummary) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleSummaryValidator:
    """Runs every rule of a masking rule summary."""

    rules: list[MaskingRuleSummaryRule]

    def validate(self, item: MaskingRuleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_summary_validator() -> MaskingRuleSummaryValidator:
    return MaskingRuleSummaryValidator(
        rules=[MaskingRuleSummaryRequiredCountryRule(message="masking rule summary needs a value"), MaskingRuleSummaryRequiredReviewerRule(message="masking rule summary needs an entry"), MaskingRuleSummaryLabelLengthRule(max_length=64), MaskingRuleSummaryDurationMinutesRangeRule(min=1000, max=86400)],
    )


class MaskingRuleSummaryStore(Protocol):
    """Keeps masking rule summaries by code."""

    def find(self, code: str) -> MaskingRuleSummary | None: ...

    def save(self, item: MaskingRuleSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleSummary]: ...


@dataclass
class MemoryMaskingRuleSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleSummary]
    order: list[str]

    def find(self, code: str) -> MaskingRuleSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleSummary) -> None:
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

    def list(self) -> list[MaskingRuleSummary]:
        out: list[MaskingRuleSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_summary_store() -> MaskingRuleSummaryStore:
    return MemoryMaskingRuleSummaryStore(items={}, order=[])


@dataclass
class CachedMaskingRuleSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleSummaryStore
    entries: dict[str, MaskingRuleSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleSummary]:
        return self.inner.list()


def new_cached_masking_rule_summary_store(
    inner: MemoryMaskingRuleSummaryStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleSummaryStore:
    return CachedMaskingRuleSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleSummaryQuery:
    """Selects masking rule summaries. Empty fields match all."""

    country: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleSummary]) -> list[MaskingRuleSummary]:
        matched: list[MaskingRuleSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_summaries(
    store: MaskingRuleSummaryStore,
    query: MaskingRuleSummaryQuery,
) -> list[MaskingRuleSummary]:
    return query.apply(store.list())


class MaskingRuleSummaryFactor(Protocol):
    """One step of the masking rule summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleSummary, value: float) -> float: ...


@dataclass
class FlaggedMaskingRuleSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMaskingRuleSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMaskingRuleSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MaskingRuleSummaryEngine:
    """Runs the masking rule summary steps in order and keeps a trace of each."""

    steps: list[MaskingRuleSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleSummary) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[MaskingRuleSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_summary_engine(flags: Registry) -> MaskingRuleSummaryEngine:
    return MaskingRuleSummaryEngine(
        steps=[FlaggedMaskingRuleSummaryAdjuster(flags=flags, flag="masking-rule-summary-batched", percent=7.8), MinimumMaskingRuleSummaryAdjuster(minimum=23.4), TieredMaskingRuleSummaryAdjuster(bounds=[1204.0, 6516.0], rates=[0.86, 0.82])],
        trace=[],
        floor=4.3,
        ceiling=64412.7,
    )


@dataclass
class MaskingRuleSummaryReport:
    """Totals of masking rule summaries by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_masking_rule_summary_report(
    title: str,
    items: list[MaskingRuleSummary],
    clock: Clock,
) -> MaskingRuleSummaryReport:
    groups: dict[str, list[MaskingRuleSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return MaskingRuleSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleSummaryManager:
    """Moves masking rule summaries through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleSummaryStore
    validator: MaskingRuleSummaryValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule summary {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_masking_rule_summary_manager(
    store: MaskingRuleSummaryStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRuleSummaryManager:
    return MaskingRuleSummaryManager(
        store=store,
        validator=default_masking_rule_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_summary_engine(flags),
    )


def probe_masking_rule_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_masking_rule_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
