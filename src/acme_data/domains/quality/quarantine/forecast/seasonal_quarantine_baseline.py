"""Seasonal quarantine baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.notice.manual_quarantine_manifest import manual_quarantine_manifest_weight
from acme_data.domains.quality.quarantine.notice.quarantine_notice import QuarantineNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQuarantineBaselineStatus(StrEnum):
    """Where a seasonal quarantine baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalQuarantineBaseline:
    """A seasonal quarantine baseline as the quarantine team keeps it."""

    code: str
    name: str
    amount: float
    minimum: float
    label: str
    row_count: int
    score: float
    ratio: float
    status: SeasonalQuarantineBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQuarantineBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQuarantineBaselineStatus) -> bool:
        match self.status:
            case SeasonalQuarantineBaselineStatus.CREATED:
                return next_ == SeasonalQuarantineBaselineStatus.VALIDATED
            case SeasonalQuarantineBaselineStatus.VALIDATED:
                return next_ == SeasonalQuarantineBaselineStatus.PUBLISHED or next_ == SeasonalQuarantineBaselineStatus.RETIRED
            case SeasonalQuarantineBaselineStatus.PUBLISHED:
                match next_:
                    case SeasonalQuarantineBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQuarantineBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal quarantine baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal quarantine baseline'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.minimum - self.score, 2)

    def copy(self) -> SeasonalQuarantineBaseline:
        return SeasonalQuarantineBaseline(
            code=self.code,
            name=self.name,
            amount=self.amount,
            minimum=self.minimum,
            label=self.label,
            row_count=self.row_count,
            score=self.score,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_quarantine_baseline(code: str, name: str) -> SeasonalQuarantineBaseline:
    """Starts a seasonal quarantine baseline in status created."""
    return SeasonalQuarantineBaseline(
        code=code,
        name=name,
        amount=0.0,
        minimum=0.0,
        label="",
        row_count=0,
        score=0.0,
        ratio=0.0,
        status=SeasonalQuarantineBaselineStatus.CREATED,
    )


class SeasonalQuarantineBaselineRule(Protocol):
    """A rule a seasonal quarantine baseline must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQuarantineBaseline) -> list[str]: ...


@dataclass
class SeasonalQuarantineBaselineScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQuarantineBaseline) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQuarantineBaselineNameLengthRule:
    max_length: int

    def check(self, item: SeasonalQuarantineBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQuarantineBaselineAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQuarantineBaseline) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQuarantineBaselineMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQuarantineBaseline) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQuarantineBaselineValidator:
    """Runs every rule of a seasonal quarantine baseline."""

    rules: list[SeasonalQuarantineBaselineRule]

    def validate(self, item: SeasonalQuarantineBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalQuarantineBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQuarantineBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_quarantine_baseline_validator() -> SeasonalQuarantineBaselineValidator:
    return SeasonalQuarantineBaselineValidator(
        rules=[SeasonalQuarantineBaselineScoreRangeRule(min=4.2, max=655.7), SeasonalQuarantineBaselineNameLengthRule(max_length=3600), SeasonalQuarantineBaselineAmountRangeRule(min=2.9, max=352.2), SeasonalQuarantineBaselineMinimumRangeRule(min=9.3, max=960.0)],
    )


class SeasonalQuarantineBaselineStore(Protocol):
    """Keeps seasonal quarantine baselines by code."""

    def find(self, code: str) -> SeasonalQuarantineBaseline | None: ...

    def save(self, item: SeasonalQuarantineBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQuarantineBaseline]: ...


@dataclass
class MemorySeasonalQuarantineBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQuarantineBaseline]
    order: list[str]

    def find(self, code: str) -> SeasonalQuarantineBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQuarantineBaseline) -> None:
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

    def list(self) -> list[SeasonalQuarantineBaseline]:
        out: list[SeasonalQuarantineBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_quarantine_baseline_store() -> SeasonalQuarantineBaselineStore:
    return MemorySeasonalQuarantineBaselineStore(items={}, order=[])


@dataclass
class CachedSeasonalQuarantineBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQuarantineBaselineStore
    entries: dict[str, SeasonalQuarantineBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQuarantineBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQuarantineBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQuarantineBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQuarantineBaseline]:
        return self.inner.list()


def new_cached_seasonal_quarantine_baseline_store(
    inner: MemorySeasonalQuarantineBaselineStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQuarantineBaselineStore:
    return CachedSeasonalQuarantineBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQuarantineBaselineQuery:
    """Selects seasonal quarantine baselines. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQuarantineBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQuarantineBaseline]) -> list[SeasonalQuarantineBaseline]:
        matched: list[SeasonalQuarantineBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_quarantine_baselines(
    store: SeasonalQuarantineBaselineStore,
    query: SeasonalQuarantineBaselineQuery,
) -> list[SeasonalQuarantineBaseline]:
    return query.apply(store.list())


class SeasonalQuarantineBaselineAdjuster(Protocol):
    """One step of the seasonal quarantine baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQuarantineBaseline, value: float) -> float: ...


@dataclass
class FlaggedSeasonalQuarantineBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalQuarantineBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameSeasonalQuarantineBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalQuarantineBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalQuarantineBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQuarantineBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalQuarantineBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQuarantineBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalQuarantineBaselineEngine:
    """Runs the seasonal quarantine baseline steps in order and keeps a trace of each."""

    steps: list[SeasonalQuarantineBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalQuarantineBaseline) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[SeasonalQuarantineBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_quarantine_baseline_engine(flags: Registry) -> SeasonalQuarantineBaselineEngine:
    return SeasonalQuarantineBaselineEngine(
        steps=[FlaggedSeasonalQuarantineBaselineAdjuster(flags=flags, flag="seasonal-quarantine-baseline-scheduled", percent=-7.1), NameSeasonalQuarantineBaselineAdjuster(factors={"retail": 1.36, "central": 0.87, "west": 0.94}), PercentSeasonalQuarantineBaselineAdjuster(percent=8.1), TieredSeasonalQuarantineBaselineAdjuster(bounds=[2971.0, 2993.0, 9818.0], rates=[0.98, 1.03, 0.88])],
        trace=[],
        floor=1.0,
        ceiling=57983.2,
    )


@dataclass
class SeasonalQuarantineBaselineView:
    """How screens and exports show a seasonal quarantine baseline."""

    code_text: str
    name_text: str
    amount_text: str
    minimum: str
    label_text: str
    row_count_text: str
    score: str
    ratio: str
    status_label: str


def to_seasonal_quarantine_baseline_view(item: SeasonalQuarantineBaseline) -> SeasonalQuarantineBaselineView:
    return SeasonalQuarantineBaselineView(
        code_text=item.code,
        name_text=item.name,
        amount_text=format(item.amount, ".2f"),
        minimum=format(item.minimum, ".2f"),
        label_text=item.label,
        row_count_text=str(item.row_count),
        score=format(item.score, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_quarantine_baseline_views(
    items: list[SeasonalQuarantineBaseline],
) -> list[SeasonalQuarantineBaselineView]:
    views: list[SeasonalQuarantineBaselineView] = []
    for item in items:
        views.append(to_seasonal_quarantine_baseline_view(item))
    return views


def sum_seasonal_quarantine_baseline_view(view: SeasonalQuarantineBaselineView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_minimum = float(view.minimum)
    parsed_row_count = int(view.row_count_text)
    return parsed_amount + parsed_minimum + float(parsed_row_count)


@dataclass
class SeasonalQuarantineBaselineReport:
    """Totals of seasonal quarantine baselines by name."""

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


def build_seasonal_quarantine_baseline_report(
    title: str,
    items: list[SeasonalQuarantineBaseline],
    clock: Clock,
) -> SeasonalQuarantineBaselineReport:
    groups: dict[str, list[SeasonalQuarantineBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalQuarantineBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return SeasonalQuarantineBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalQuarantineBaselineWorkflow:
    """Moves seasonal quarantine baselines through their life cycle and keeps a journal of what it did."""

    store: SeasonalQuarantineBaselineStore
    validator: SeasonalQuarantineBaselineValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalQuarantineBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal quarantine baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalQuarantineBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal quarantine baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalQuarantineBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal quarantine baseline {code} not found")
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


def new_seasonal_quarantine_baseline_workflow(
    store: SeasonalQuarantineBaselineStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalQuarantineBaselineWorkflow:
    return SeasonalQuarantineBaselineWorkflow(
        store=store,
        validator=default_seasonal_quarantine_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_quarantine_baseline_engine(flags),
    )


def seasonal_quarantine_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_seasonal_quarantine_baseline_code(code: str) -> str:
    """Puts a seasonal quarantine baseline code in its canonical SQB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQB-"):
        return clean
    return f"SQB-{clean.replace(' ', '-')}"


def summarize_quarantine_notices_for_baseline(items: list[QuarantineNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_seasonal_quarantine_baselines_from_notice(
    items: list[QuarantineNotice],
) -> list[SeasonalQuarantineBaseline]:
    out: list[SeasonalQuarantineBaseline] = []
    for item in items:
        derived = new_seasonal_quarantine_baseline(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_seasonal_quarantine_baseline(item: SeasonalQuarantineBaseline) -> float:
    return manual_quarantine_manifest_weight(9, True)
