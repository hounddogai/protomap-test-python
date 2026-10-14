"""Default masking rule forecasts: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.batch.seasonal_audit_estimate import normalize_seasonal_audit_estimate_code
from acme_data.domains.governance.audit.batch.seasonal_audit_summary import SeasonalAuditSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultMaskingRuleForecastStatus(StrEnum):
    """Where a default masking rule forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultMaskingRuleForecast:
    """The record of a default masking rule forecast and its current status."""

    code: str
    name: str
    feature_name: str
    revision: int
    job_id: str
    sequence: int
    status: DefaultMaskingRuleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMaskingRuleForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultMaskingRuleForecastStatus) -> bool:
        match self.status:
            case DefaultMaskingRuleForecastStatus.REQUESTED:
                match next_:
                    case DefaultMaskingRuleForecastStatus.GRANTED | DefaultMaskingRuleForecastStatus.EXPIRED:
                        return True
                return False
            case DefaultMaskingRuleForecastStatus.GRANTED:
                match next_:
                    case DefaultMaskingRuleForecastStatus.EXPIRED:
                        return True
                return False
            case DefaultMaskingRuleForecastStatus.REVOKED:
                return next_ == DefaultMaskingRuleForecastStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultMaskingRuleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default masking rule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) * float(self.revision), 2)

    def copy(self) -> DefaultMaskingRuleForecast:
        return DefaultMaskingRuleForecast(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            revision=self.revision,
            job_id=self.job_id,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_masking_rule_forecast(code: str, name: str) -> DefaultMaskingRuleForecast:
    """Starts a default masking rule forecast in status requested."""
    return DefaultMaskingRuleForecast(
        code=code,
        name=name,
        feature_name="",
        revision=0,
        job_id="",
        sequence=0,
        status=DefaultMaskingRuleForecastStatus.REQUESTED,
    )


class DefaultMaskingRuleForecastRule(Protocol):
    """A rule a default masking rule forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMaskingRuleForecast) -> list[str]: ...


@dataclass
class DefaultMaskingRuleForecastRequiredCodeRule:
    message: str

    def check(self, item: DefaultMaskingRuleForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMaskingRuleForecastJobIdLengthRule:
    max_length: int

    def check(self, item: DefaultMaskingRuleForecast) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMaskingRuleForecastFeatureNameLengthRule:
    max_length: int

    def check(self, item: DefaultMaskingRuleForecast) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMaskingRuleForecastSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMaskingRuleForecast) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DefaultMaskingRuleForecastValidator:
    """Runs every rule of a default masking rule forecast."""

    rules: list[DefaultMaskingRuleForecastRule]

    def validate(self, item: DefaultMaskingRuleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultMaskingRuleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMaskingRuleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_masking_rule_forecast_validator() -> DefaultMaskingRuleForecastValidator:
    return DefaultMaskingRuleForecastValidator(
        rules=[DefaultMaskingRuleForecastRequiredCodeRule(message="default masking rule forecast needs an entry"), DefaultMaskingRuleForecastJobIdLengthRule(max_length=80), DefaultMaskingRuleForecastFeatureNameLengthRule(max_length=80), DefaultMaskingRuleForecastSequenceRangeRule(min=64, max=120)],
    )


class DefaultMaskingRuleForecastStore(Protocol):
    """Keeps default masking rule forecasts by code."""

    def find(self, code: str) -> DefaultMaskingRuleForecast | None: ...

    def save(self, item: DefaultMaskingRuleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMaskingRuleForecast]: ...


@dataclass
class MemoryDefaultMaskingRuleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMaskingRuleForecast]
    order: list[str]

    def find(self, code: str) -> DefaultMaskingRuleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMaskingRuleForecast) -> None:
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

    def list(self) -> list[DefaultMaskingRuleForecast]:
        out: list[DefaultMaskingRuleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_masking_rule_forecast_store() -> DefaultMaskingRuleForecastStore:
    return MemoryDefaultMaskingRuleForecastStore(items={}, order=[])


@dataclass
class CachedDefaultMaskingRuleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMaskingRuleForecastStore
    entries: dict[str, DefaultMaskingRuleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMaskingRuleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMaskingRuleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMaskingRuleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMaskingRuleForecast]:
        return self.inner.list()


def new_cached_default_masking_rule_forecast_store(
    inner: MemoryDefaultMaskingRuleForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultMaskingRuleForecastStore:
    return CachedDefaultMaskingRuleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMaskingRuleForecastQuery:
    """Selects default masking rule forecasts. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMaskingRuleForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMaskingRuleForecast]) -> list[DefaultMaskingRuleForecast]:
        matched: list[DefaultMaskingRuleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_masking_rule_forecasts(
    store: DefaultMaskingRuleForecastStore,
    query: DefaultMaskingRuleForecastQuery,
) -> list[DefaultMaskingRuleForecast]:
    return query.apply(store.list())


class DefaultMaskingRuleForecastFactor(Protocol):
    """One step of the default masking rule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float: ...


@dataclass
class MinimumDefaultMaskingRuleForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultMaskingRuleForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultMaskingRuleForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDefaultMaskingRuleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultMaskingRuleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultMaskingRuleForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMaskingRuleForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultMaskingRuleForecastEngine:
    """Runs the default masking rule forecast steps in order and keeps a trace of each."""

    steps: list[DefaultMaskingRuleForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultMaskingRuleForecast) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultMaskingRuleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_masking_rule_forecast_engine(flags: Registry) -> DefaultMaskingRuleForecastEngine:
    return DefaultMaskingRuleForecastEngine(
        steps=[MinimumDefaultMaskingRuleForecastAdjuster(minimum=9.6), FlaggedDefaultMaskingRuleForecastAdjuster(flags=flags, flag="default-masking-rule-forecast-seasonal", percent=8.4), CapDefaultMaskingRuleForecastAdjuster(cap=45048.0), NameDefaultMaskingRuleForecastAdjuster(factors={"east": 1.17, "retail": 1.24}), RoundingDefaultMaskingRuleForecastAdjuster(step=0.05), TieredDefaultMaskingRuleForecastAdjuster(bounds=[468.0, 6869.0, 7433.0, 8735.0], rates=[1.12, 0.83, 0.87, 0.85])],
        trace=[],
        floor=0.5,
        ceiling=30081.8,
    )


@dataclass
class DefaultMaskingRuleForecastReport:
    """Totals of default masking rule forecasts by name."""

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


def build_default_masking_rule_forecast_report(
    title: str,
    items: list[DefaultMaskingRuleForecast],
    clock: Clock,
) -> DefaultMaskingRuleForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultMaskingRuleForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultMaskingRuleForecastService:
    """Moves default masking rule forecasts through their life cycle and keeps a journal of what it did."""

    store: DefaultMaskingRuleForecastStore
    validator: DefaultMaskingRuleForecastValidator
    clock: Clock
    journal: list[str]
    engine: DefaultMaskingRuleForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultMaskingRuleForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultMaskingRuleForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule forecast {code} not found")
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


def new_default_masking_rule_forecast_service(
    store: DefaultMaskingRuleForecastStore,
    clock: Clock,
    flags: Registry,
) -> DefaultMaskingRuleForecastService:
    return DefaultMaskingRuleForecastService(
        store=store,
        validator=default_default_masking_rule_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_default_masking_rule_forecast_engine(flags),
    )


def classify_default_masking_rule_forecast(score: float) -> str:
    """Names the band a default masking rule forecast score falls in."""
    if score < 3.1:
        return "minimal"
    if score < 6.4:
        return "high"
    if score < 41.6:
        return "ok"
    if score < 60.0:
        return "medium"
    return "watch"


def default_masking_rule_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_masking_rule_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95296.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95296.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_masking_rule_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_seasonal_audit_summaries_for_forecast(items: list[SeasonalAuditSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_default_masking_rule_forecasts_from_summary(
    items: list[SeasonalAuditSummary],
) -> list[DefaultMaskingRuleForecast]:
    out: list[DefaultMaskingRuleForecast] = []
    for item in items:
        derived = new_default_masking_rule_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_default_masking_rule_forecast_extra(item: DefaultMaskingRuleForecast) -> str:
    return normalize_seasonal_audit_estimate_code(item.code)
