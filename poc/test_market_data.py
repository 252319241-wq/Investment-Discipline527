from datetime import datetime, timezone
import unittest

from poc.market_data import MarketUnavailable, parse_request, read_observation


NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


class Records:
    def __init__(self, values):
        self.values = values

    def sort_values(self, field):
        return Records(sorted(self.values, key=lambda row: row[field]))

    def tail(self, limit):
        return Records(self.values[-limit:])

    def to_dict(self, mode):
        if mode != "records":
            raise ValueError("unsupported conversion")
        return self.values


class MarketProvider:
    def __init__(self, primary, fallback=(), nav=()):
        self.primary = primary
        self.fallback = fallback
        self.nav = nav
        self.calls = []

    def fund_etf_hist_em(self, **params):
        self.calls.append(("primary", params))
        if isinstance(self.primary, Exception):
            raise self.primary
        return Records(self.primary)

    def fund_etf_hist_sina(self, **params):
        self.calls.append(("fallback", params))
        return Records(self.fallback)

    def fund_open_fund_info_em(self, **params):
        self.calls.append(("nav", params))
        return Records(self.nav)


class MarketDataTest(unittest.TestCase):
    close = parse_request("market=sse&code=513500&kind=close")

    def test_public_only_query_rejects_extra_fields_and_invalid_keys(self):
        examples = (
            "market=sse&code=513500&kind=close&quantity=20",
            "market=sse&market=szse&code=513500",
            "market=sse&code=%20&kind=close",
            "market=cn_fund&code=110027&kind=close",
        )
        for query in examples:
            with self.subTest(query=query), self.assertRaises(ValueError):
                parse_request(query)

    def test_primary_uses_the_latest_unadjusted_value(self):
        provider = MarketProvider([{"日期": "2026-12-02", "收盘": "2.5"}, {"日期": "2026-12-01", "收盘": "2.4"}])
        observation = read_observation(provider, self.close, now=NOW)
        self.assertEqual((observation.valuation_date, observation.value), ("2026-12-02", "2.5"))
        self.assertEqual(observation.provider, "akshare-eastmoney-etf")
        self.assertEqual(provider.calls[0][1]["adjust"], "")

    def test_valid_fallback_records_separate_provider_and_date(self):
        provider = MarketProvider(ValueError(), [{"date": "2026-12-01", "close": "2.48"}])
        observation = read_observation(provider, self.close, now=NOW)
        self.assertEqual((observation.provider, observation.valuation_date), ("akshare-sina-etf", "2026-12-01"))
        self.assertEqual(provider.calls[-1], ("fallback", {"symbol": "sh513500"}))

    def test_missing_or_invalid_values_do_not_become_zero(self):
        provider = MarketProvider([], [{"date": "2026-12-02", "close": "NaN"}])
        with self.assertRaises(MarketUnavailable):
            read_observation(provider, self.close, now=NOW)

    def test_nav_has_valuation_and_retrieval_dates(self):
        request = parse_request("market=cn_fund&code=110027&kind=unit_nav")
        provider = MarketProvider([], nav=[{"净值日期": "2026-12-02", "单位净值": "2.0912"}])
        observation = read_observation(provider, request, now=NOW)
        self.assertEqual(observation.valuation_date, "2026-12-02")
        self.assertEqual(observation.retrieved_at, NOW.isoformat())
        self.assertEqual(observation.kind, "unit_nav")
