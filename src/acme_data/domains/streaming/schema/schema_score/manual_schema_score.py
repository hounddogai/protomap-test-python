"""Manual schema scores: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_forecast import consumer_lag_forecast_bucket
from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_request import ConsumerLagRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualSchemaScoreStatus(StrEnum):
    """Where a manual schema score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualSchemaScore:
    """A manual schema score. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    contact_email: str
    limit: int
    owner_team: str
    status: ManualSchemaScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSchemaScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualSchemaScoreStatus) -> bool:
        match self.status:
            case ManualSchemaScoreStatus.DRAFT:
                return next_ == ManualSchemaScoreStatus.ACTIVE
            case ManualSchemaScoreStatus.PENDING:
                return next_ == ManualSchemaScoreStatus.SUSPENDED
            case ManualSchemaScoreStatus.ACTIVE:
                match next_:
                    case ManualSchemaScoreStatus.SUSPENDED | ManualSchemaScoreStatus.CLOSED:
                        return True
                return False
            case ManualSchemaScoreStatus.SUSPENDED:
                match next_:
                    case ManualSchemaScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualSchemaScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schema score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual schema score'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.limit) * self.rate, 2)

    def copy(self) -> ManualSchemaScore:
        return ManualSchemaScore(
            code=self.code,
            title=self.title,
            rate=self.rate,
            contact_email=self.contact_email,
            limit=self.limit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_schema_score(code: str, title: str) -> ManualSchemaScore:
    """Starts a manual schema score in status draft."""
    return ManualSchemaScore(
        code=code,
        title=title,
        rate=0.0,
        contact_email="",
        limit=0,
        owner_team="",
        status=ManualSchemaScoreStatus.DRAFT,
    )


class ManualSchemaScoreRule(Protocol):
    """A rule a manual schema score must pass. Check returns its problems, or none."""

    def check(self, item: ManualSchemaScore) -> list[str]: ...


@dataclass
class ManualSchemaScoreAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ManualSchemaScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is below minimum"]
        return []


@dataclass
class ManualSchemaScoreRequiredContactEmailRule:
    message: str

    def check(self, item: ManualSchemaScore) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSchemaScoreLimitRangeRule:
    min: int
    max: int

    def check(self, item: ManualSchemaScore) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualSchemaScoreCodePrefixRule:
    prefix: str

    def check(self, item: ManualSchemaScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualSchemaScoreCodeLengthRule:
    max_length: int

    def check(self, item: ManualSchemaScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSchemaScoreRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualSchemaScore) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualSchemaScoreValidator:
    """Runs every rule of a manual schema score."""

    rules: list[ManualSchemaScoreRule]

    def validate(self, item: ManualSchemaScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualSchemaScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSchemaScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schema_score_validator() -> ManualSchemaScoreValidator:
    return ManualSchemaScoreValidator(
        rules=[ManualSchemaScoreAllowedOwnerTeamRule(allowed=["capped", "adaptive"]), ManualSchemaScoreRequiredContactEmailRule(message="manual schema score needs this field"), ManualSchemaScoreLimitRangeRule(min=64, max=1000), ManualSchemaScoreCodePrefixRule(prefix="ACM"), ManualSchemaScoreCodeLengthRule(max_length=120), ManualSchemaScoreRateRangeRule(min=9.7, max=1313.3)],
    )


class ManualSchemaScoreStore(Protocol):
    """Keeps manual schema scores by code."""

    def find(self, code: str) -> ManualSchemaScore | None: ...

    def save(self, item: ManualSchemaScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSchemaScore]: ...


@dataclass
class MemoryManualSchemaScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSchemaScore]
    order: list[str]

    def find(self, code: str) -> ManualSchemaScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSchemaScore) -> None:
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

    def list(self) -> list[ManualSchemaScore]:
        out: list[ManualSchemaScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schema_score_store() -> ManualSchemaScoreStore:
    return MemoryManualSchemaScoreStore(items={}, order=[])


@dataclass
class CachedManualSchemaScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSchemaScoreStore
    entries: dict[str, ManualSchemaScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSchemaScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSchemaScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSchemaScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSchemaScore]:
        return self.inner.list()


def new_cached_manual_schema_score_store(
    inner: MemoryManualSchemaScoreStore,
    ttl: int,
    clock: Clock,
) -> ManualSchemaScoreStore:
    return CachedManualSchemaScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualSchemaScoreQuery:
    """Selects manual schema scores. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSchemaScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSchemaScore]) -> list[ManualSchemaScore]:
        matched: list[ManualSchemaScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schema_scores(
    store: ManualSchemaScoreStore,
    query: ManualSchemaScoreQuery,
) -> list[ManualSchemaScore]:
    return query.apply(store.list())


class ManualSchemaScoreStep(Protocol):
    """One step of the manual schema score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSchemaScore, value: float) -> float: ...


@dataclass
class CapManualSchemaScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualSchemaScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamManualSchemaScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ManualSchemaScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualSchemaScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualSchemaScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualSchemaScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualSchemaScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualSchemaScoreEngine:
    """Runs the manual schema score steps in order and keeps a trace of each."""

    steps: list[ManualSchemaScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualSchemaScore) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ManualSchemaScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_schema_score_engine() -> ManualSchemaScoreEngine:
    return ManualSchemaScoreEngine(
        steps=[CapManualSchemaScoreAdjuster(cap=24759.0), OwnerTeamManualSchemaScoreAdjuster(factors={"retail": 1.3, "east": 0.96}), MinimumManualSchemaScoreAdjuster(minimum=24.5), RoundingManualSchemaScoreAdjuster(step=0.5)],
        trace=[],
        floor=1.4,
        ceiling=18793.0,
    )


@dataclass
class ManualSchemaScoreView:
    """How screens and exports show a manual schema score."""

    code: str
    title: str
    rate_text: str
    contact_email_text: str
    limit: str
    owner_team: str
    status_label: str


def to_manual_schema_score_view(item: ManualSchemaScore) -> ManualSchemaScoreView:
    return ManualSchemaScoreView(
        code=truncate(item.code, 64),
        title=item.title,
        rate_text=format(item.rate, ".2f"),
        contact_email_text=truncate(item.contact_email, 120),
        limit=str(item.limit),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_manual_schema_score_views(items: list[ManualSchemaScore]) -> list[ManualSchemaScoreView]:
    views: list[ManualSchemaScoreView] = []
    for item in items:
        views.append(to_manual_schema_score_view(item))
    return views


def sum_manual_schema_score_view(view: ManualSchemaScoreView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_limit = int(view.limit)
    return parsed_rate + float(parsed_limit)


@dataclass
class ManualSchemaScoreReport:
    """Totals of manual schema scores by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_manual_schema_score_report(
    title: str,
    items: list[ManualSchemaScore],
    clock: Clock,
) -> ManualSchemaScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualSchemaScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualSchemaScoreService:
    """Moves manual schema scores through their life cycle and keeps a journal of what it did."""

    store: ManualSchemaScoreStore
    validator: ManualSchemaScoreValidator
    clock: Clock
    journal: list[str]
    engine: ManualSchemaScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schema score {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSchemaScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schema score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSchemaScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schema score {code} not found")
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


def new_manual_schema_score_service(store: ManualSchemaScoreStore, clock: Clock) -> ManualSchemaScoreService:
    return ManualSchemaScoreService(
        store=store,
        validator=default_manual_schema_score_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_schema_score_engine(),
    )


def manual_schema_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_schema_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_manual_schema_score(score: float) -> str:
    """Names the band a manual schema score score falls in."""
    if score < 38.3:
        return "high"
    if score < 49.2:
        return "critical"
    if score < 54.4:
        return "watch"
    return "minimal"


def summarize_consumer_lag_requests_for_score(items: list[ConsumerLagRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_manual_schema_scores_from_request(items: list[ConsumerLagRequest]) -> list[ManualSchemaScore]:
    out: list[ManualSchemaScore] = []
    for item in items:
        derived = new_manual_schema_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_manual_schema_score(item: ManualSchemaScore) -> str:
    return consumer_lag_forecast_bucket(item.projected_total())
