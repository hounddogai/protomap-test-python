"""Glossary term exceptions: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermExceptionStatus(StrEnum):
    """Where a glossary term exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermException:
    """A glossary term exception. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    active: bool
    sample_rate: float
    channel: str
    rate: float
    priority: int
    status: GlossaryTermExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermExceptionStatus) -> bool:
        match self.status:
            case GlossaryTermExceptionStatus.OPEN:
                return next_ == GlossaryTermExceptionStatus.ARCHIVED
            case GlossaryTermExceptionStatus.IN_REVIEW:
                match next_:
                    case GlossaryTermExceptionStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermExceptionStatus.RESOLVED:
                match next_:
                    case GlossaryTermExceptionStatus.REOPENED | GlossaryTermExceptionStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermExceptionStatus.REOPENED:
                match next_:
                    case GlossaryTermExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'glossary term exception'} {self.code}"

    def net_value(self) -> float:
        return round(self.rate + float(self.priority), 2)

    def copy(self) -> GlossaryTermException:
        return GlossaryTermException(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            active=self.active,
            sample_rate=self.sample_rate,
            channel=self.channel,
            rate=self.rate,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_glossary_term_exception(code: str, name: str) -> GlossaryTermException:
    """Starts a glossary term exception in status open."""
    return GlossaryTermException(
        code=code,
        name=name,
        null_ratio=0.0,
        active=False,
        sample_rate=0.0,
        channel="",
        rate=0.0,
        priority=0,
        status=GlossaryTermExceptionStatus.OPEN,
    )


class GlossaryTermExceptionRule(Protocol):
    """A rule a glossary term exception must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermException) -> list[str]: ...


@dataclass
class GlossaryTermExceptionRateRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermException) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermExceptionCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermExceptionNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermExceptionRequiredNameRule:
    message: str

    def check(self, item: GlossaryTermException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermExceptionValidator:
    """Runs every rule of a glossary term exception."""

    rules: list[GlossaryTermExceptionRule]

    def validate(self, item: GlossaryTermException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_exception_validator() -> GlossaryTermExceptionValidator:
    return GlossaryTermExceptionValidator(
        rules=[GlossaryTermExceptionRateRangeRule(min=7.6, max=1746.6), GlossaryTermExceptionCodeLengthRule(max_length=16), GlossaryTermExceptionNameLengthRule(max_length=3600), GlossaryTermExceptionRequiredNameRule(message="glossary term exception needs a value")],
    )


class GlossaryTermExceptionStore(Protocol):
    """Keeps glossary term exceptions by code."""

    def find(self, code: str) -> GlossaryTermException | None: ...

    def save(self, item: GlossaryTermException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermException]: ...


@dataclass
class MemoryGlossaryTermExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermException]
    order: list[str]

    def find(self, code: str) -> GlossaryTermException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermException) -> None:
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

    def list(self) -> list[GlossaryTermException]:
        out: list[GlossaryTermException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_exception_store() -> GlossaryTermExceptionStore:
    return MemoryGlossaryTermExceptionStore(items={}, order=[])


@dataclass
class CachedGlossaryTermExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermExceptionStore
    entries: dict[str, GlossaryTermException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermException]:
        return self.inner.list()


def new_cached_glossary_term_exception_store(
    inner: MemoryGlossaryTermExceptionStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermExceptionStore:
    return CachedGlossaryTermExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermExceptionQuery:
    """Selects glossary term exceptions. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermException]) -> list[GlossaryTermException]:
        matched: list[GlossaryTermException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_exceptions(
    store: GlossaryTermExceptionStore,
    query: GlossaryTermExceptionQuery,
) -> list[GlossaryTermException]:
    return query.apply(store.list())


class GlossaryTermExceptionStep(Protocol):
    """One step of the glossary term exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermException, value: float) -> float: ...


@dataclass
class PercentGlossaryTermExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlossaryTermExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermExceptionEngine:
    """Runs the glossary term exception steps in order and keeps a trace of each."""

    steps: list[GlossaryTermExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermException) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[GlossaryTermException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_exception_engine(flags: Registry) -> GlossaryTermExceptionEngine:
    return GlossaryTermExceptionEngine(
        steps=[PercentGlossaryTermExceptionAdjuster(percent=10.8), MinimumGlossaryTermExceptionAdjuster(minimum=22.2), FlaggedGlossaryTermExceptionAdjuster(flags=flags, flag="glossary-term-exception-strict", percent=5.6)],
        trace=[],
        floor=4.6,
        ceiling=2010.8,
    )


@dataclass
class GlossaryTermExceptionView:
    """How screens and exports show a glossary term exception."""

    code_text: str
    name: str
    null_ratio: str
    active: str
    sample_rate: str
    channel: str
    rate_text: str
    priority: str
    status_label: str


def to_glossary_term_exception_view(item: GlossaryTermException) -> GlossaryTermExceptionView:
    return GlossaryTermExceptionView(
        code_text=item.code,
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        sample_rate=format(item.sample_rate, ".2f"),
        channel=truncate(item.channel, 40),
        rate_text=format(item.rate, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_exception_views(items: list[GlossaryTermException]) -> list[GlossaryTermExceptionView]:
    views: list[GlossaryTermExceptionView] = []
    for item in items:
        views.append(to_glossary_term_exception_view(item))
    return views


def sum_glossary_term_exception_view(view: GlossaryTermExceptionView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_sample_rate = float(view.sample_rate)
    parsed_rate = float(view.rate_text)
    return parsed_null_ratio + parsed_sample_rate + parsed_rate


@dataclass
class GlossaryTermExceptionReport:
    """Totals of glossary term exceptions by channel."""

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


def build_glossary_term_exception_report(
    title: str,
    items: list[GlossaryTermException],
    clock: Clock,
) -> GlossaryTermExceptionReport:
    groups: dict[str, list[GlossaryTermException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return GlossaryTermExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermExceptionManager:
    """Moves glossary term exceptions through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermExceptionStore
    validator: GlossaryTermExceptionValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermExceptionStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermExceptionStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term exception {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_glossary_term_exception_manager(
    store: GlossaryTermExceptionStore,
    clock: Clock,
    flags: Registry,
) -> GlossaryTermExceptionManager:
    return GlossaryTermExceptionManager(
        store=store,
        validator=default_glossary_term_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_exception_engine(flags),
    )


def probe_glossary_term_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def glossary_term_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_glossary_term_exception(score: float) -> str:
    """Names the band a glossary term exception score falls in."""
    if score < 11.5:
        return "medium"
    if score < 39.0:
        return "critical"
    if score < 48.6:
        return "low"
    return "elevated"
