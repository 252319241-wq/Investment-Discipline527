from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from poc.investment_rules import (
    AiRequest,
    ContributionProgress,
    Coverage,
    DataStatus,
    EquityInterval,
    Evidence,
    FxRate,
    Instrument,
    Performance,
    PriceKind,
    ReviewVersions,
    StrategyReview,
    StrategyState,
    Valuation,
    confirm_strategy,
    contribution_progress,
    coverage_passes,
    etf_premium,
    evidence_matches,
    observation_status,
    portfolio_performance,
    prepare_ai_request,
)


D = Decimal
DAY = date(2026, 12, 2)
PRIOR_DAY = date(2026, 12, 1)
SHANGHAI = ZoneInfo("Asia/Shanghai")
BEFORE_CLOSE = datetime(2026, 12, 2, 17, 59, tzinfo=SHANGHAI)
CLOSE_DEADLINE = datetime(2026, 12, 2, 18, tzinfo=SHANGHAI)
ETF = Instrument("SSE", "sample-ETF", "listed")
BOND_A = Instrument("CN-fund", "sample-A", "A")
BOND_C = Instrument("CN-fund", "sample-C", "C")
ENDPOINT = "https://model.example/v1/responses"
PUBLIC_HOSTS = {"manager.example"}
EVIDENCE = Evidence(
    instrument=BOND_A,
    document="Fund prospectus",
    version="2026-12-01",
    location="Fees, page 7",
    source_url="https://manager.example/fund-prospectus.pdf",
    effective_from=PRIOR_DAY,
)
CLOSE = Valuation(ETF, DAY, "CNY", D("1.05"), PriceKind.UNADJUSTED_CLOSE)
NAV = Valuation(ETF, DAY, "CNY", D("1.00"), PriceKind.OFFICIAL_UNIT_NAV)


class MarketCriteriaTest(unittest.TestCase):
    def test_all_manual_or_empty_coverage_fails(self):
        self.assertFalse(coverage_passes(set(), []))
        self.assertFalse(coverage_passes({ETF}, [Coverage(ETF, False, True)]))

    def test_coverage_requires_every_instrument_or_its_approved_exception(self):
        expected = {ETF, BOND_A}
        self.assertFalse(coverage_passes(expected, [Coverage(ETF, True)]))
        self.assertFalse(coverage_passes(expected, [Coverage(ETF, True), Coverage(BOND_A, False)]))
        self.assertFalse(coverage_passes(expected, [Coverage(ETF, True), Coverage(BOND_C, True)]))
        self.assertTrue(coverage_passes(expected, [Coverage(ETF, True), Coverage(BOND_A, False, True)]))

    def test_duplicate_instruments_cannot_fill_the_coverage_denominator(self):
        self.assertFalse(coverage_passes({ETF}, [Coverage(ETF, True), Coverage(ETF, True)]))

    def test_close_is_usable_before_deadline_and_stale_at_deadline(self):
        policy = {"allowed_prior_date": PRIOR_DAY}
        self.assertIs(observation_status(PRIOR_DAY, DAY, BEFORE_CLOSE, CLOSE_DEADLINE, **policy), DataStatus.USABLE)
        self.assertIs(observation_status(PRIOR_DAY, DAY, CLOSE_DEADLINE, CLOSE_DEADLINE, **policy), DataStatus.STALE)

    def test_nav_is_pending_then_missing_with_a_historical_value(self):
        nav_deadline = datetime(2026, 12, 4, 23, 59, tzinfo=SHANGHAI)
        self.assertIs(observation_status(PRIOR_DAY, DAY, CLOSE_DEADLINE, nav_deadline, late_is_missing=True), DataStatus.PENDING)
        self.assertIs(observation_status(PRIOR_DAY, DAY, nav_deadline, nav_deadline, late_is_missing=True), DataStatus.MISSING)

    def test_market_conflict_is_never_usable(self):
        self.assertIs(observation_status(DAY, DAY, BEFORE_CLOSE, CLOSE_DEADLINE, conflicting=True), DataStatus.CONFLICT)
        self.assertIs(observation_status(DAY, PRIOR_DAY, BEFORE_CLOSE, CLOSE_DEADLINE), DataStatus.CONFLICT)

    def test_same_day_close_and_nav_yield_five_percent(self):
        self.assertEqual(etf_premium(CLOSE, NAV), D("0.05"))

    def test_do_not_calculate_for_indicative_nav_mismatched_date_or_unusable_inputs(self):
        self.assertIsNone(etf_premium(CLOSE, replace(NAV, day=PRIOR_DAY)))
        self.assertIsNone(etf_premium(CLOSE, replace(NAV, kind=PriceKind.INDICATIVE_NAV)))
        self.assertIsNone(etf_premium(CLOSE, replace(NAV, status=DataStatus.PENDING)))
        self.assertIsNone(etf_premium(CLOSE, replace(NAV, value=D("NaN"))))

    def test_only_the_named_prior_fx_day_is_accepted(self):
        usd_nav = replace(NAV, currency="USD", value=D("0.20"))
        fx = FxRate("USD", "CNY", PRIOR_DAY, D("5"))
        self.assertIsNone(etf_premium(CLOSE, usd_nav, fx))
        self.assertEqual(etf_premium(CLOSE, usd_nav, fx, prior_fx_day=PRIOR_DAY), D("0.05"))
        self.assertIsNone(etf_premium(CLOSE, usd_nav, replace(fx, from_currency="EUR"), prior_fx_day=PRIOR_DAY))

    def test_external_deposit_does_not_mask_subsequent_drawdown(self):
        intervals = [EquityInterval(D("100"), D("100")), EquityInterval(D("200"), D("180"))]
        self.assertEqual(portfolio_performance(intervals), [Performance(D(0), D(0)), Performance(D("-0.10"), D("0.10"))])

    def test_dividend_stays_inside_the_portfolio(self):
        shares, ex_price, dividend = D("10"), D("9"), D("10")
        cash_value = shares * ex_price + dividend
        reinvested_value = (shares + dividend / ex_price) * ex_price
        for value in (cash_value, reinvested_value):
            with self.subTest(value=value):
                result = portfolio_performance([EquityInterval(D("100"), value)])
                self.assertIsNotNone(result)
                self.assertEqual(result[0].cumulative_return.quantize(D("0.0001")), D(0))
                self.assertEqual(result[0].drawdown.quantize(D("0.0001")), D(0))

    def test_missing_equity_before_a_flow_prevents_a_return(self):
        self.assertIsNone(portfolio_performance([EquityInterval(D("100"), None)]))
        self.assertIsNone(portfolio_performance([EquityInterval(D(0), D("100"))]))


class StrategyCriteriaTest(unittest.TestCase):
    versions = ReviewVersions("plan-1", "rules-1", "evidence-1")
    approved = StrategyReview(StrategyState.APPROVED, versions)
    valid_data = (DataStatus.USABLE,)

    def test_strategy_requires_explicit_confirmation(self):
        self.assertIs(confirm_strategy(self.approved, self.versions, self.valid_data, user_confirmed=False), StrategyState.APPROVED)
        self.assertIs(confirm_strategy(self.approved, self.versions, self.valid_data, user_confirmed=True), StrategyState.EFFECTIVE)

    def test_any_changed_version_requires_review(self):
        for field in ("plan", "rules", "evidence"):
            with self.subTest(field=field):
                changed = replace(self.versions, **{field: "changed"})
                self.assertIs(confirm_strategy(self.approved, changed, self.valid_data, user_confirmed=True), StrategyState.REVIEW_REQUIRED)

    def test_missing_or_stale_evidence_never_activates_plan(self):
        for status in ((), (DataStatus.STALE,), (DataStatus.MISSING,), (DataStatus.CONFLICT,)):
            with self.subTest(status=status):
                self.assertIs(confirm_strategy(self.approved, self.versions, status, user_confirmed=True), StrategyState.UNVERIFIED)

    def test_conflicting_and_previously_effective_reviews_cannot_reactivate_a_plan(self):
        conflict = StrategyReview(StrategyState.CONFLICT, self.versions)
        effective = StrategyReview(StrategyState.EFFECTIVE, self.versions)
        self.assertIs(confirm_strategy(conflict, self.versions, self.valid_data, user_confirmed=True), StrategyState.CONFLICT)
        self.assertIs(confirm_strategy(effective, self.versions, self.valid_data, user_confirmed=True), StrategyState.REVIEW_REQUIRED)

    def test_contribution_due_is_distinct_from_unrecorded_or_confirmed_missed(self):
        target = D("100")
        self.assertIs(contribution_progress(DAY, DAY, target, None), ContributionProgress.PENDING)
        self.assertIs(contribution_progress(PRIOR_DAY, DAY, target, None), ContributionProgress.UNRECORDED)
        self.assertIs(contribution_progress(PRIOR_DAY, DAY, target, D(0)), ContributionProgress.OVERDUE)
        self.assertIs(contribution_progress(PRIOR_DAY, DAY, target, D("95")), ContributionProgress.OVERDUE)
        self.assertIs(contribution_progress(PRIOR_DAY, DAY, target, D("100")), ContributionProgress.MET)


class AiCriteriaTest(unittest.TestCase):
    def test_evidence_must_match_share_class_host_period_and_field(self):
        self.assertTrue(evidence_matches(EVIDENCE, BOND_A, DAY, PUBLIC_HOSTS))
        self.assertFalse(evidence_matches(EVIDENCE, BOND_C, DAY, PUBLIC_HOSTS))
        self.assertFalse(evidence_matches(replace(EVIDENCE, effective_until=DAY), BOND_A, DAY, PUBLIC_HOSTS))
        self.assertFalse(evidence_matches(replace(EVIDENCE, location=""), BOND_A, DAY, PUBLIC_HOSTS))
        self.assertFalse(evidence_matches(replace(EVIDENCE, source_url="https://unknown.example/doc"), BOND_A, DAY, PUBLIC_HOSTS))
        self.assertFalse(evidence_matches(replace(EVIDENCE, source_url="https://[invalid/doc"), BOND_A, DAY, PUBLIC_HOSTS))

    def test_public_research_has_no_personal_fields(self):
        request = prepare_ai_request(ENDPOINT, "test-model", (EVIDENCE,), {})
        self.assertEqual(request, AiRequest(ENDPOINT, "test-model", (EVIDENCE,), ()))

    def test_canceled_personal_summary_produces_no_request(self):
        self.assertIsNone(prepare_ai_request(ENDPOINT, "test-model", (EVIDENCE,), {"horizon": "10 years"}))

    def test_consent_is_bound_to_destination_model_evidence_and_values(self):
        summary = {"horizon": "10 years"}
        consent = AiRequest(ENDPOINT, "test-model", (EVIDENCE,), tuple(summary.items()))
        self.assertEqual(prepare_ai_request(ENDPOINT, "test-model", (EVIDENCE,), summary, consent), consent)
        self.assertIsNone(prepare_ai_request("https://other.example/v1", "test-model", (EVIDENCE,), summary, consent))
        self.assertIsNone(prepare_ai_request(ENDPOINT, "other-model", (EVIDENCE,), summary, consent))
        self.assertIsNone(prepare_ai_request(ENDPOINT, "test-model", (), summary, consent))
        self.assertIsNone(prepare_ai_request(ENDPOINT, "test-model", (EVIDENCE,), {"horizon": "20 years"}, consent))

    def test_inputs_cannot_append_unapproved_notes_or_credentials(self):
        with self.assertRaises(ValueError):
            prepare_ai_request(ENDPOINT, "test-model", (EVIDENCE,), {"research_notes": "private"})
        with self.assertRaises(ValueError):
            prepare_ai_request("http://model.example/v1", "test-model", (), {})
        with self.assertRaises(ValueError):
            prepare_ai_request(ENDPOINT + "?credential=example", "test-model", (), {})
