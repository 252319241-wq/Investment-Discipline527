# /// script
# requires-python = ">=3.11"
# dependencies = ["akshare==1.20.73"]
# ///
"""Loopback-only market data PoC. Observations require separate freshness checks."""

import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class MarketRequest:
    market: str
    code: str
    kind: str


@dataclass(frozen=True)
class Observation:
    market: str
    code: str
    kind: str
    provider: str
    valuation_date: str
    retrieved_at: str
    currency: str
    value: str


class MarketUnavailable(Exception):
    pass


def parse_request(query: str) -> MarketRequest:
    fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
    if set(fields) != {"market", "code", "kind"} or any(len(v) != 1 for v in fields.values()):
        raise ValueError("Expected only the market, code and kind fields")
    market, code, kind = (fields[key][0] for key in ("market", "code", "kind"))
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("Expected a six-digit public instrument code")
    if kind == "close" and market in {"sse", "szse"}:
        return MarketRequest(market, code, kind)
    if kind == "unit_nav" and market in {"sse", "szse", "cn_fund"}:
        return MarketRequest(market, code, kind)
    raise ValueError("Unsupported market and observation kind")


def read_observation(
    akshare, request: MarketRequest, *, now: datetime | None = None
) -> Observation:
    current = now or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise ValueError("The observation time requires a time zone")
    today = current.astimezone(ZoneInfo("Asia/Shanghai")).date()
    if request.kind == "unit_nav":
        providers = [
            (
                "akshare-eastmoney-nav",
                lambda: akshare.fund_open_fund_info_em(symbol=request.code, indicator="单位净值走势"),
                "净值日期",
                "单位净值",
            )
        ]
    else:
        prefix = "sh" if request.market == "sse" else "sz"
        providers = [
            (
                "akshare-eastmoney-etf",
                lambda: akshare.fund_etf_hist_em(
                    symbol=request.code,
                    period="daily",
                    start_date=(today - timedelta(days=35)).strftime("%Y%m%d"),
                    end_date=today.strftime("%Y%m%d"),
                    adjust="",
                ),
                "日期",
                "收盘",
            ),
            (
                "akshare-sina-etf",
                lambda: akshare.fund_etf_hist_sina(symbol=prefix + request.code),
                "date",
                "close",
            ),
        ]
    failures = []
    for provider, fetch, date_field, value_field in providers:
        try:
            rows = fetch().sort_values(date_field).tail(1).to_dict("records")
            if not rows:
                raise ValueError("empty series")
            row = rows[0]
            observed = date.fromisoformat(str(row[date_field])[:10])
            value = Decimal(str(row[value_field]))
            if observed > today or not value.is_finite() or value <= 0:
                raise ValueError("invalid date or price")
            return Observation(
                request.market,
                request.code,
                request.kind,
                provider,
                observed.isoformat(),
                (current if now is not None else datetime.now(timezone.utc)).isoformat(),
                "CNY",
                format(value, "f"),
            )
        except Exception as error:
            # Adapters may raise requests, JSON, or dataframe errors. Keep raw payloads local.
            failures.append(f"{provider}: {type(error).__name__}")
    raise MarketUnavailable(", ".join(failures))


def make_handler(akshare):
    class MarketHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            try:
                url = urlsplit(self.path)
            except ValueError:
                self.send_json(400, {"error": "invalid_market_request"})
                return
            if url.path != "/v1/observation":
                self.send_json(404, {"error": "unknown_route"})
                return
            try:
                request = parse_request(url.query)
            except ValueError:
                self.send_json(400, {"error": "invalid_market_request"})
                return
            try:
                observation = read_observation(akshare, request)
            except MarketUnavailable as error:
                self.send_json(503, {"error": "market_unavailable", "sources": str(error)})
                return
            self.send_json(200, asdict(observation))

        def send_json(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return MarketHandler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    import akshare

    with ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(akshare)) as server:
        print(f"Market data PoC listening on http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
