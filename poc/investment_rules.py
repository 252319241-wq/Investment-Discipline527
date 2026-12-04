"""Executable reference for the V1.1 data, discipline, and AI request criteria."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Iterable
from urllib.parse import urlsplit


class DataStatus(Enum):
    USABLE = "usable"
    PENDING = "pending"
    STALE = "stale"
    MISSING = "missing"
    CONFLICT = "conflict"


def observation_status(
    observed: date | None,
    expected: date,
    now: datetime,
    deadline: datetime,
    *,
    allowed_prior_date: date | None = None,
    late_is_missing: bool = False,
    conflicting: bool = False,
) -> DataStatus:
    """The caller supplies dates and deadlines from the relevant market calendar."""
    if now.utcoffset() is None or deadline.utcoffset() is None:
        raise ValueError("Observation times require an explicit time zone")
    if allowed_prior_date is not None and allowed_prior_date >= expected:
        raise ValueError("The prior date must precede the expected date")
    if conflicting or (observed is not None and observed > expected):
        return DataStatus.CONFLICT
    if observed == expected:
        return DataStatus.USABLE
    if now < deadline:
        if observed is not None and observed == allowed_prior_date:
            return DataStatus.USABLE
        return DataStatus.PENDING
    if observed is None or late_is_missing:
        return DataStatus.MISSING
    return DataStatus.STALE


@dataclass(frozen=True)
class Instrument:
    market: str
    code: str
    share_class: str


@dataclass(frozen=True)
class Coverage:
    instrument: Instrument
    automatic: bool
    exception_accepted: bool = False


def coverage_passes(expected: set[Instrument], entries: Iterable[Coverage]) -> bool:
    rows: dict[Instrument, Coverage] = {}
    for entry in entries:
        if entry.instrument in rows:
            return False
        rows[entry.instrument] = entry
    return (
        rows.keys() == expected
        and any(row.automatic for row in rows.values())
        and all(row.automatic or row.exception_accepted for row in rows.values())
    )


class PriceKind(Enum):
    UNADJUSTED_CLOSE = "unadjusted_close"
    OFFICIAL_UNIT_NAV = "official_unit_nav"
    INDICATIVE_NAV = "indicative_nav"


@dataclass(frozen=True)
class Valuation:
    instrument: Instrument
    day: date
    currency: str
    value: Decimal
    kind: PriceKind
    status: DataStatus = DataStatus.USABLE


@dataclass(frozen=True)
class FxRate:
    from_currency: str
    to_currency: str
    day: date
    value: Decimal
    status: DataStatus = DataStatus.USABLE


def etf_premium(
    close: Valuation,
    nav: Valuation,
    fx: FxRate | None = None,
    *,
    prior_fx_day: date | None = None,
) -> Decimal | None:
    if (
        close.instrument != nav.instrument
        or close.day != nav.day
        or close.kind is not PriceKind.UNADJUSTED_CLOSE
        or nav.kind is not PriceKind.OFFICIAL_UNIT_NAV
        or close.status is not DataStatus.USABLE
        or nav.status is not DataStatus.USABLE
        or not all(v.is_finite() and v > 0 for v in (close.value, nav.value))
    ):
        return None
    nav_value = nav.value
    if close.currency != nav.currency:
        if (
            fx is None
            or fx.status is not DataStatus.USABLE
            or (fx.from_currency, fx.to_currency) != (nav.currency, close.currency)
            or fx.day > close.day
            or fx.day not in (close.day, prior_fx_day)
            or not fx.value.is_finite()
            or fx.value <= 0
        ):
            return None
        nav_value *= fx.value
    return close.value / nav_value - Decimal(1)


@dataclass(frozen=True)
class EquityInterval:
    """Open after the previous external flow and close before the next one."""

    open: Decimal | None
    close: Decimal | None


@dataclass(frozen=True)
class Performance:
    cumulative_return: Decimal
    drawdown: Decimal


def portfolio_performance(intervals: Iterable[EquityInterval]) -> list[Performance] | None:
    index = peak = Decimal(1)
    series = []
    for interval in intervals:
        start, end = interval.open, interval.close
        if start is None or end is None or not start.is_finite() or not end.is_finite():
            return None
        if start <= 0 or end < 0:
            return None
        index *= end / start
        peak = max(peak, index)
        series.append(Performance(index - 1, 1 - index / peak))
    return series or None


@dataclass(frozen=True)
class Evidence:
    instrument: Instrument
    document: str
    version: str
    location: str
    source_url: str
    effective_from: date
    effective_until: date | None = None


def evidence_matches(
    evidence: Evidence, instrument: Instrument, as_of: date, trusted_hosts: set[str]
) -> bool:
    try:
        source = urlsplit(evidence.source_url)
        host = source.hostname
    except ValueError:
        return False
    return (
        evidence.instrument == instrument
        and all(value.strip() for value in (evidence.document, evidence.version, evidence.location))
        and source.scheme == "https"
        and host in trusted_hosts
        and source.username is None
        and evidence.effective_from <= as_of
        and (evidence.effective_until is None or as_of < evidence.effective_until)
    )


class StrategyState(Enum):
    DRAFT = "draft"
    APPROVED = "approved"
    CONFLICT = "conflict"
    UNVERIFIED = "unverified"
    REVIEW_REQUIRED = "review_required"
    EFFECTIVE = "effective"


@dataclass(frozen=True)
class ReviewVersions:
    plan: str
    rules: str
    evidence: str


@dataclass(frozen=True)
class StrategyReview:
    state: StrategyState
    versions: ReviewVersions


def confirm_strategy(
    review: StrategyReview,
    current_versions: ReviewVersions,
    required_data: tuple[DataStatus, ...],
    *,
    user_confirmed: bool,
) -> StrategyState:
    # This reference consumes a review from the local rules engine, never a model response.
    if review.state is StrategyState.EFFECTIVE:
        return StrategyState.REVIEW_REQUIRED
    if review.state is not StrategyState.APPROVED:
        return review.state
    if review.versions != current_versions:
        return StrategyState.REVIEW_REQUIRED
    if not required_data or any(status is not DataStatus.USABLE for status in required_data):
        return StrategyState.UNVERIFIED
    return StrategyState.EFFECTIVE if user_confirmed else StrategyState.APPROVED


class ContributionProgress(Enum):
    PENDING = "pending"
    UNRECORDED = "unrecorded"
    OVERDUE = "overdue"
    MET = "met"


def contribution_progress(
    due: date, as_of: date, target: Decimal, confirmed_total: Decimal | None
) -> ContributionProgress:
    if not target.is_finite() or target <= 0:
        raise ValueError("The contribution target must be positive")
    if confirmed_total is not None:
        if not confirmed_total.is_finite() or confirmed_total < 0:
            raise ValueError("The confirmed contribution total cannot be negative")
        if confirmed_total >= target:
            return ContributionProgress.MET
    if as_of <= due:
        return ContributionProgress.PENDING
    if confirmed_total is None:
        return ContributionProgress.UNRECORDED
    return ContributionProgress.OVERDUE


@dataclass(frozen=True)
class AiRequest:
    endpoint: str
    model: str
    public_evidence: tuple[Evidence, ...]
    approved_summary: tuple[tuple[str, str], ...]


SUMMARY_FIELDS = frozenset({"horizon", "risk_tolerance", "budget", "target_allocation", "holding_weights"})


def prepare_ai_request(
    endpoint: str,
    model: str,
    public_evidence: tuple[Evidence, ...],
    selected_summary: dict[str, str],
    consent: AiRequest | None = None,
) -> AiRequest | None:
    """Return a payload proposal only when the selected data and destination are authorized."""
    url = urlsplit(endpoint)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ValueError("The model endpoint requires HTTPS and no inline credentials")
    if not model.strip() or selected_summary.keys() - SUMMARY_FIELDS:
        raise ValueError("Unexpected model or personal summary fields")
    request = AiRequest(endpoint, model, public_evidence, tuple(sorted(selected_summary.items())))
    if selected_summary and request != consent:
        return None
    return request
