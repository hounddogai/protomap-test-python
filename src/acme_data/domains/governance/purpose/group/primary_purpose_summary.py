"""Primary purpose summaries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.ledger.fallback_access_request_plan import (
    classify_fallback_access_request_plan,
)
from acme_data.domains.governance.access_request.ledger.pending_access_request_ledger import (
    PendingAccessRequestLedger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryPurposeSummaryStatus(StrEnum):
    """Where a primary purpose summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryPurposeSummary:
    """One primary purpose summary, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    source: str
    contact_email: str
    timezone: str
    score: float
    status: PrimaryPurposeSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPurposeSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPurposeSummaryStatus) -> bool:
        match self.status:
            case PrimaryPurposeSummaryStatus.NEW:
                return next_ == PrimaryPurposeSummaryStatus.RUNNING or next_ == PrimaryPurposeSummaryStatus.FAILED
            case PrimaryPurposeSummaryStatus.QUEUED:
                match next_:
                    case PrimaryPurposeSummaryStatus.FAILED:
                        return True
                return False
            case PrimaryPurposeSummaryStatus.RUNNING:
                match next_:
                    case PrimaryPurposeSummaryStatus.DONE | PrimaryPurposeSummaryStatus.FAILED:
                        return True
                return False
            case PrimaryPurposeSummaryStatus.DONE:
                return next_ == PrimaryPurposeSummaryStatus.FAILED
        return False

    def move_to(self, next_: PrimaryPurposeSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary purpose summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryPurposeSummary:
        return PrimaryPurposeSummary(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            source=self.source,
            contact_email=self.contact_email,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_purpose_summary(code: str, title: str) -> PrimaryPurposeSummary:
    """Starts a primary purpose summary in status new."""
    return PrimaryPurposeSummary(
        code=code,
        title=title,
        model_id="",
        source="",
        contact_email="",
        timezone="",
        score=0.0,
        status=PrimaryPurposeSummaryStatus.NEW,
    )


class PrimaryPurposeSummaryRule(Protocol):
    """A rule a primary purpose summary must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPurposeSummary) -> list[str]: ...


@dataclass
class PrimaryPurposeSummaryCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryPurposeSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class PrimaryPurposeSummarySourceLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeSummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeSummaryCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryPurposeSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryPurposeSummaryValidator:
    """Runs every rule of a primary purpose summary."""

    rules: list[PrimaryPurposeSummaryRule]

    def validate(self, item: PrimaryPurposeSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryPurposeSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPurposeSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_purpose_summary_validator() -> PrimaryPurposeSummaryValidator:
    return PrimaryPurposeSummaryValidator(
        rules=[PrimaryPurposeSummaryCodeLengthRule(max_length=80), PrimaryPurposeSummaryAllowedCodeRule(allowed=["capped"]), PrimaryPurposeSummarySourceLengthRule(max_length=86400), PrimaryPurposeSummaryCodePrefixRule(prefix="OPS")],
    )


class PrimaryPurposeSummaryStore(Protocol):
    """Keeps primary purpose summaries by code."""

    def find(self, code: str) -> PrimaryPurposeSummary | None: ...

    def save(self, item: PrimaryPurposeSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPurposeSummary]: ...


@dataclass
class MemoryPrimaryPurposeSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPurposeSummary]
    order: list[str]

    def find(self, code: str) -> PrimaryPurposeSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPurposeSummary) -> None:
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

    def list(self) -> list[PrimaryPurposeSummary]:
        out: list[PrimaryPurposeSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_purpose_summary_store() -> PrimaryPurposeSummaryStore:
    return MemoryPrimaryPurposeSummaryStore(items={}, order=[])


@dataclass
class CachedPrimaryPurposeSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPurposeSummaryStore
    entries: dict[str, PrimaryPurposeSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPurposeSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPurposeSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPurposeSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPurposeSummary]:
        return self.inner.list()


def new_cached_primary_purpose_summary_store(
    inner: MemoryPrimaryPurposeSummaryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPurposeSummaryStore:
    return CachedPrimaryPurposeSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPurposeSummaryQuery:
    """Selects primary purpose summaries. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPurposeSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPurposeSummary]) -> list[PrimaryPurposeSummary]:
        matched: list[PrimaryPurposeSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_purpose_summaries(
    store: PrimaryPurposeSummaryStore,
    query: PrimaryPurposeSummaryQuery,
) -> list[PrimaryPurposeSummary]:
    return query.apply(store.list())


class PrimaryPurposeSummaryFactor(Protocol):
    """One step of the primary purpose summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float: ...


@dataclass
class MinimumPrimaryPurposeSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimaryPurposeSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPrimaryPurposeSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePrimaryPurposeSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryPurposeSummaryScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingPrimaryPurposeSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryPurposeSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryPurposeSummaryEngine:
    """Runs the primary purpose summary steps in order and keeps a trace of each."""

    steps: list[PrimaryPurposeSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryPurposeSummary) -> float:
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

    def evaluate_all(self, items: list[PrimaryPurposeSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_purpose_summary_engine() -> PrimaryPurposeSummaryEngine:
    return PrimaryPurposeSummaryEngine(
        steps=[MinimumPrimaryPurposeSummaryAdjuster(minimum=8.0), CapPrimaryPurposeSummaryAdjuster(cap=23611.0), PercentPrimaryPurposeSummaryAdjuster(percent=-6.6), SourcePrimaryPurposeSummaryAdjuster(factors={"south": 0.82, "online": 0.8, "west": 1.16}), PrimaryPurposeSummaryScoreOffsetAdjuster(weight=0.67), RoundingPrimaryPurposeSummaryAdjuster(step=0.05)],
        trace=[],
        floor=1.0,
        ceiling=55821.4,
    )


@dataclass
class PrimaryPurposeSummaryView:
    """How screens and exports show a primary purpose summary."""

    code_text: str
    title: str
    model_id: str
    source: str
    contact_email: str
    timezone_text: str
    score: str
    status_label: str


def to_primary_purpose_summary_view(item: PrimaryPurposeSummary) -> PrimaryPurposeSummaryView:
    return PrimaryPurposeSummaryView(
        code_text=item.code,
        title=item.title,
        model_id=item.model_id,
        source=truncate(item.source, 80),
        contact_email=truncate(item.contact_email, 80),
        timezone_text=item.timezone,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_purpose_summary_views(items: list[PrimaryPurposeSummary]) -> list[PrimaryPurposeSummaryView]:
    views: list[PrimaryPurposeSummaryView] = []
    for item in items:
        views.append(to_primary_purpose_summary_view(item))
    return views


def sum_primary_purpose_summary_view(view: PrimaryPurposeSummaryView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class PrimaryPurposeSummaryReport:
    """Totals of primary purpose summaries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_purpose_summary_report(
    title: str,
    items: list[PrimaryPurposeSummary],
    clock: Clock,
) -> PrimaryPurposeSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryPurposeSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryPurposeSummaryCoordinator:
    """Moves primary purpose summaries through their life cycle and keeps a journal of what it did."""

    store: PrimaryPurposeSummaryStore
    validator: PrimaryPurposeSummaryValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryPurposeSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPurposeSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPurposeSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose summary {code} not found")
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


def new_primary_purpose_summary_coordinator(
    store: PrimaryPurposeSummaryStore,
    clock: Clock,
) -> PrimaryPurposeSummaryCoordinator:
    return PrimaryPurposeSummaryCoordinator(
        store=store,
        validator=default_primary_purpose_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_purpose_summary_engine(),
    )


def primary_purpose_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_purpose_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33472.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33472.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_purpose_summary_code(code: str) -> str:
    """Puts a primary purpose summary code in its canonical PPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPS-"):
        return clean
    return f"PPS-{clean.replace(' ', '-')}"


def primary_purpose_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_pending_access_request_ledgers_for_summary(
    items: list[PendingAccessRequestLedger],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_purpose_summaries_from_ledger(
    items: list[PendingAccessRequestLedger],
) -> list[PrimaryPurposeSummary]:
    out: list[PrimaryPurposeSummary] = []
    for item in items:
        derived = new_primary_purpose_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_primary_purpose_summary(item: PrimaryPurposeSummary) -> str:
    return classify_fallback_access_request_plan(item.measured_value())
