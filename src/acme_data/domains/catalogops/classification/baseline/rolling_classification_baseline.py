"""Rolling classification baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.proposal.adaptive_glossary_term_metric import (
    AdaptiveGlossaryTermMetric,
    adaptive_glossary_term_metric_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingClassificationBaselineStatus(StrEnum):
    """Where a rolling classification baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingClassificationBaseline:
    """A rolling classification baseline. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    timezone: str
    locale: str
    quantity: int
    grace_days: int
    job_id: str
    starts_at: int
    feature_name: str
    currency: str
    status: RollingClassificationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationBaselineStatus) -> bool:
        match self.status:
            case RollingClassificationBaselineStatus.DRAFT:
                match next_:
                    case RollingClassificationBaselineStatus.PENDING | RollingClassificationBaselineStatus.CLOSED:
                        return True
                return False
            case RollingClassificationBaselineStatus.PENDING:
                return next_ == RollingClassificationBaselineStatus.CLOSED
            case RollingClassificationBaselineStatus.ACTIVE:
                return next_ == RollingClassificationBaselineStatus.CLOSED
            case RollingClassificationBaselineStatus.SUSPENDED:
                return next_ == RollingClassificationBaselineStatus.CLOSED
        return False

    def move_to(self, next_: RollingClassificationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.limit) - float(self.grace_days), 2)

    def copy(self) -> RollingClassificationBaseline:
        return RollingClassificationBaseline(
            code=self.code,
            name=self.name,
            limit=self.limit,
            timezone=self.timezone,
            locale=self.locale,
            quantity=self.quantity,
            grace_days=self.grace_days,
            job_id=self.job_id,
            starts_at=self.starts_at,
            feature_name=self.feature_name,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_classification_baseline(code: str, name: str) -> RollingClassificationBaseline:
    """Starts a rolling classification baseline in status draft."""
    return RollingClassificationBaseline(
        code=code,
        name=name,
        limit=0,
        timezone="",
        locale="",
        quantity=0,
        grace_days=0,
        job_id="",
        starts_at=0,
        feature_name="",
        currency="",
        status=RollingClassificationBaselineStatus.DRAFT,
    )


class RollingClassificationBaselineRule(Protocol):
    """A rule a rolling classification baseline must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationBaseline) -> list[str]: ...


@dataclass
class RollingClassificationBaselineQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingClassificationBaseline) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RollingClassificationBaselineRequiredLocaleRule:
    message: str

    def check(self, item: RollingClassificationBaseline) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationBaselineCodeLengthRule:
    max_length: int

    def check(self, item: RollingClassificationBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationBaselineCodePrefixRule:
    prefix: str

    def check(self, item: RollingClassificationBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingClassificationBaselineNameLengthRule:
    max_length: int

    def check(self, item: RollingClassificationBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationBaselineAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: RollingClassificationBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is below minimum"]
        return []


@dataclass
class RollingClassificationBaselineValidator:
    """Runs every rule of a rolling classification baseline."""

    rules: list[RollingClassificationBaselineRule]

    def validate(self, item: RollingClassificationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingClassificationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_baseline_validator() -> RollingClassificationBaselineValidator:
    return RollingClassificationBaselineValidator(
        rules=[RollingClassificationBaselineQuantityRangeRule(min=16, max=80), RollingClassificationBaselineRequiredLocaleRule(message="rolling classification baseline needs a value"), RollingClassificationBaselineCodeLengthRule(max_length=80), RollingClassificationBaselineCodePrefixRule(prefix="REF"), RollingClassificationBaselineNameLengthRule(max_length=255), RollingClassificationBaselineAllowedJobIdRule(allowed=["adaptive", "legacy"])],
    )


class RollingClassificationBaselineStore(Protocol):
    """Keeps rolling classification baselines by code."""

    def find(self, code: str) -> RollingClassificationBaseline | None: ...

    def save(self, item: RollingClassificationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingClassificationBaseline]: ...


@dataclass
class MemoryRollingClassificationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingClassificationBaseline]
    order: list[str]

    def find(self, code: str) -> RollingClassificationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingClassificationBaseline) -> None:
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

    def list(self) -> list[RollingClassificationBaseline]:
        out: list[RollingClassificationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_classification_baseline_store() -> RollingClassificationBaselineStore:
    return MemoryRollingClassificationBaselineStore(items={}, order=[])


@dataclass
class CachedRollingClassificationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingClassificationBaselineStore
    entries: dict[str, RollingClassificationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingClassificationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingClassificationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingClassificationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingClassificationBaseline]:
        return self.inner.list()


def new_cached_rolling_classification_baseline_store(
    inner: MemoryRollingClassificationBaselineStore,
    ttl: int,
    clock: Clock,
) -> RollingClassificationBaselineStore:
    return CachedRollingClassificationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingClassificationBaselineQuery:
    """Selects rolling classification baselines. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingClassificationBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingClassificationBaseline]) -> list[RollingClassificationBaseline]:
        matched: list[RollingClassificationBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_classification_baselines(
    store: RollingClassificationBaselineStore,
    query: RollingClassificationBaselineQuery,
) -> list[RollingClassificationBaseline]:
    return query.apply(store.list())


class RollingClassificationBaselineStep(Protocol):
    """One step of the rolling classification baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationBaseline, value: float) -> float: ...


@dataclass
class CapRollingClassificationBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingClassificationBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingClassificationBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingClassificationBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingClassificationBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingClassificationBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingClassificationBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingClassificationBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingClassificationBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingClassificationBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingClassificationBaselineEngine:
    """Runs the rolling classification baseline steps in order and keeps a trace of each."""

    steps: list[RollingClassificationBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingClassificationBaseline) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingClassificationBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_classification_baseline_engine(flags: Registry) -> RollingClassificationBaselineEngine:
    return RollingClassificationBaselineEngine(
        steps=[CapRollingClassificationBaselineAdjuster(cap=47770.0), FlaggedRollingClassificationBaselineAdjuster(flags=flags, flag="rolling-classification-baseline-regional", percent=-5.2), MinimumRollingClassificationBaselineAdjuster(minimum=39.5), RoundingRollingClassificationBaselineAdjuster(step=0.1), TieredRollingClassificationBaselineAdjuster(bounds=[288.0, 2305.0, 4372.0, 6433.0], rates=[1.11, 0.85, 0.9, 1.0])],
        trace=[],
        floor=2.4,
        ceiling=15351.3,
    )


@dataclass
class RollingClassificationBaselineView:
    """How screens and exports show a rolling classification baseline."""

    code: str
    name_text: str
    limit_text: str
    timezone: str
    locale_text: str
    quantity: str
    grace_days: str
    job_id: str
    starts_at_text: str
    feature_name: str
    currency: str
    status_label: str


def to_rolling_classification_baseline_view(
    item: RollingClassificationBaseline,
) -> RollingClassificationBaselineView:
    return RollingClassificationBaselineView(
        code=item.code,
        name_text=item.name,
        limit_text=str(item.limit),
        timezone=item.timezone,
        locale_text=truncate(item.locale, 120),
        quantity=str(item.quantity),
        grace_days=str(item.grace_days),
        job_id=item.job_id,
        starts_at_text=str(item.starts_at),
        feature_name=item.feature_name,
        currency=truncate(item.currency, 40),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_classification_baseline_views(
    items: list[RollingClassificationBaseline],
) -> list[RollingClassificationBaselineView]:
    views: list[RollingClassificationBaselineView] = []
    for item in items:
        views.append(to_rolling_classification_baseline_view(item))
    return views


def sum_rolling_classification_baseline_view(view: RollingClassificationBaselineView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_limit) + float(parsed_quantity) + float(parsed_grace_days)


@dataclass
class RollingClassificationBaselineReport:
    """Totals of rolling classification baselines by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rolling_classification_baseline_report(
    title: str,
    items: list[RollingClassificationBaseline],
    clock: Clock,
) -> RollingClassificationBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingClassificationBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingClassificationBaselineDesk:
    """Moves rolling classification baselines through their life cycle and keeps a journal of what it did."""

    store: RollingClassificationBaselineStore
    validator: RollingClassificationBaselineValidator
    clock: Clock
    journal: list[str]
    engine: RollingClassificationBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingClassificationBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingClassificationBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_classification_baseline_desk(
    store: RollingClassificationBaselineStore,
    clock: Clock,
    flags: Registry,
) -> RollingClassificationBaselineDesk:
    return RollingClassificationBaselineDesk(
        store=store,
        validator=default_rolling_classification_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_classification_baseline_engine(flags),
    )


def rolling_classification_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25608.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25608.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_classification_baseline_code(code: str) -> str:
    """Puts a rolling classification baseline code in its canonical RCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCB-"):
        return clean
    return f"RCB-{clean.replace(' ', '-')}"


def rolling_classification_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_rolling_classification_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-classification-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_glossary_term_metrics_for_baseline(
    items: list[AdaptiveGlossaryTermMetric],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_rolling_classification_baselines_from_metric(
    items: list[AdaptiveGlossaryTermMetric],
) -> list[RollingClassificationBaseline]:
    out: list[RollingClassificationBaseline] = []
    for item in items:
        derived = new_rolling_classification_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_rolling_classification_baseline(item: RollingClassificationBaseline) -> str:
    return adaptive_glossary_term_metric_bucket(item.weighted_load())
