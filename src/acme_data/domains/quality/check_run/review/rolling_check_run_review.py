"""Rolling check run reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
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
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingCheckRunReviewStatus(StrEnum):
    """Where a rolling check run review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingCheckRunReview:
    """The record of a rolling check run review and its current status."""

    code: str
    label: str
    watermark: int
    null_ratio: float
    budget: float
    revision: int
    schema_version: int
    external_ref: str
    status: RollingCheckRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCheckRunReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingCheckRunReviewStatus) -> bool:
        match self.status:
            case RollingCheckRunReviewStatus.PROPOSED:
                match next_:
                    case RollingCheckRunReviewStatus.REJECTED:
                        return True
                return False
            case RollingCheckRunReviewStatus.APPROVED:
                match next_:
                    case RollingCheckRunReviewStatus.REJECTED:
                        return True
                return False
            case RollingCheckRunReviewStatus.REJECTED:
                match next_:
                    case RollingCheckRunReviewStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCheckRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling check run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'rolling check run review'} {self.code}"

    def net_total(self) -> float:
        return round(self.null_ratio * float(self.watermark), 2)

    def copy(self) -> RollingCheckRunReview:
        return RollingCheckRunReview(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            null_ratio=self.null_ratio,
            budget=self.budget,
            revision=self.revision,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_check_run_review(code: str, label: str) -> RollingCheckRunReview:
    """Starts a rolling check run review in status proposed."""
    return RollingCheckRunReview(
        code=code,
        label=label,
        watermark=0,
        null_ratio=0.0,
        budget=0.0,
        revision=0,
        schema_version=0,
        external_ref="",
        status=RollingCheckRunReviewStatus.PROPOSED,
    )


class RollingCheckRunReviewRule(Protocol):
    """A rule a rolling check run review must pass. Check returns its problems, or none."""

    def check(self, item: RollingCheckRunReview) -> list[str]: ...


@dataclass
class RollingCheckRunReviewBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RollingCheckRunReview) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RollingCheckRunReviewRequiredLabelRule:
    message: str

    def check(self, item: RollingCheckRunReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCheckRunReviewWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingCheckRunReview) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RollingCheckRunReviewValidator:
    """Runs every rule of a rolling check run review."""

    rules: list[RollingCheckRunReviewRule]

    def validate(self, item: RollingCheckRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingCheckRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCheckRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_check_run_review_validator() -> RollingCheckRunReviewValidator:
    return RollingCheckRunReviewValidator(
        rules=[RollingCheckRunReviewBudgetRangeRule(min=0.9, max=4384.3), RollingCheckRunReviewRequiredLabelRule(message="rolling check run review needs an entry"), RollingCheckRunReviewWatermarkRangeRule(min=16, max=32)],
    )


class RollingCheckRunReviewStore(Protocol):
    """Keeps rolling check run reviews by code."""

    def find(self, code: str) -> RollingCheckRunReview | None: ...

    def save(self, item: RollingCheckRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCheckRunReview]: ...


@dataclass
class MemoryRollingCheckRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCheckRunReview]
    order: list[str]

    def find(self, code: str) -> RollingCheckRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCheckRunReview) -> None:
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

    def list(self) -> list[RollingCheckRunReview]:
        out: list[RollingCheckRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_check_run_review_store() -> RollingCheckRunReviewStore:
    return MemoryRollingCheckRunReviewStore(items={}, order=[])


@dataclass
class CachedRollingCheckRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCheckRunReviewStore
    entries: dict[str, RollingCheckRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCheckRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCheckRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCheckRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCheckRunReview]:
        return self.inner.list()


def new_cached_rolling_check_run_review_store(
    inner: MemoryRollingCheckRunReviewStore,
    ttl: int,
    clock: Clock,
) -> RollingCheckRunReviewStore:
    return CachedRollingCheckRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCheckRunReviewQuery:
    """Selects rolling check run reviews. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCheckRunReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCheckRunReview]) -> list[RollingCheckRunReview]:
        matched: list[RollingCheckRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_check_run_reviews(
    store: RollingCheckRunReviewStore,
    query: RollingCheckRunReviewQuery,
) -> list[RollingCheckRunReview]:
    return query.apply(store.list())


class RollingCheckRunReviewStep(Protocol):
    """One step of the rolling check run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCheckRunReview, value: float) -> float: ...


@dataclass
class TieredRollingCheckRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingCheckRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingCheckRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCheckRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingCheckRunReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCheckRunReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingCheckRunReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCheckRunReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingCheckRunReviewNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: RollingCheckRunReview, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumRollingCheckRunReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCheckRunReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingCheckRunReviewEngine:
    """Runs the rolling check run review steps in order and keeps a trace of each."""

    steps: list[RollingCheckRunReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCheckRunReview) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RollingCheckRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_check_run_review_engine(flags: Registry) -> RollingCheckRunReviewEngine:
    return RollingCheckRunReviewEngine(
        steps=[TieredRollingCheckRunReviewAdjuster(bounds=[2318.0, 2511.0], rates=[0.85, 0.87]), FlaggedRollingCheckRunReviewAdjuster(flags=flags, flag="rolling-check-run-review-rolling", percent=3.0), RoundingRollingCheckRunReviewAdjuster(step=0.5), CapRollingCheckRunReviewAdjuster(cap=4833.0), RollingCheckRunReviewNullRatioOffsetAdjuster(weight=0.87), MinimumRollingCheckRunReviewAdjuster(minimum=32.0)],
        trace=[],
        floor=2.7,
        ceiling=21931.5,
    )


@dataclass
class RollingCheckRunReviewView:
    """How screens and exports show a rolling check run review."""

    code: str
    label: str
    watermark: str
    null_ratio: str
    budget_text: str
    revision: str
    schema_version: str
    external_ref: str
    status_label: str


def to_rolling_check_run_review_view(item: RollingCheckRunReview) -> RollingCheckRunReviewView:
    return RollingCheckRunReviewView(
        code=truncate(item.code, 40),
        label=item.label,
        watermark=str(item.watermark),
        null_ratio=format(item.null_ratio, ".2f"),
        budget_text=format(item.budget, ".2f"),
        revision=str(item.revision),
        schema_version=str(item.schema_version),
        external_ref=truncate(item.external_ref, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_check_run_review_views(items: list[RollingCheckRunReview]) -> list[RollingCheckRunReviewView]:
    views: list[RollingCheckRunReviewView] = []
    for item in items:
        views.append(to_rolling_check_run_review_view(item))
    return views


def sum_rolling_check_run_review_view(view: RollingCheckRunReviewView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_null_ratio = float(view.null_ratio)
    parsed_budget = float(view.budget_text)
    return float(parsed_watermark) + parsed_null_ratio + parsed_budget


@dataclass
class RollingCheckRunReviewReport:
    """Totals of rolling check run reviews by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rolling_check_run_review_report(
    title: str,
    items: list[RollingCheckRunReview],
    clock: Clock,
) -> RollingCheckRunReviewReport:
    groups: dict[str, list[RollingCheckRunReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingCheckRunReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RollingCheckRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingCheckRunReviewDesk:
    """Moves rolling check run reviews through their life cycle and keeps a journal of what it did."""

    store: RollingCheckRunReviewStore
    validator: RollingCheckRunReviewValidator
    clock: Clock
    journal: list[str]
    engine: RollingCheckRunReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling check run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCheckRunReviewStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling check run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCheckRunReviewStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling check run review {code} not found")
        result = self.engine.evaluate(item)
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


def new_rolling_check_run_review_desk(
    store: RollingCheckRunReviewStore,
    clock: Clock,
    flags: Registry,
) -> RollingCheckRunReviewDesk:
    return RollingCheckRunReviewDesk(
        store=store,
        validator=default_rolling_check_run_review_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_check_run_review_engine(flags),
    )


def normalize_rolling_check_run_review_code(code: str) -> str:
    """Puts a rolling check run review code in its canonical RCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRR-"):
        return clean
    return f"RCRR-{clean.replace(' ', '-')}"


def rolling_check_run_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def rolling_check_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65043.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65043.0:
            break
        spent += amount
        accepted += 1
    return accepted
