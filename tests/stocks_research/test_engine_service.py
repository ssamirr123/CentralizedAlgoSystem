from __future__ import annotations

from datetime import datetime

from trading.core.config import load_settings
from trading.stocks_research import repository, service
from trading.stocks_research.engine import ScanParams, run_scan

from .fakes import FakeFetcher, bars, great_raw, weak_raw

UNIVERSE = [{"symbol": s, "name": s.title(), "industry": "X"} for s in ("AAA", "BBB", "CCC", "DDD")]


def _fetcher():
    return FakeFetcher(
        universe=UNIVERSE,
        price_map={
            "AAA.NS": bars(trend=0.5, last_volume_mult=3.0),   # passes all
            "BBB.NS": bars(trend=0.5, last_volume_mult=1.5),   # fails volume
            "CCC.NS": bars(trend=0.5, last_volume_mult=4.0),   # passes tech, weak fundamentals
            "DDD.NS": bars(trend=-0.5, last_volume_mult=5.0),  # fails RSI
        },
        fund_map={"AAA.NS": great_raw(), "CCC.NS": weak_raw(), "BBB.NS": great_raw(), "DDD.NS": great_raw()},
    )


def test_run_scan_filters_ranks_and_fetches_fundamentals_only_for_tech_passers():
    f = _fetcher()
    out = run_scan(ScanParams(market="NSE"), f)
    assert [r["ticker"] for r in out.results] == ["AAA"]
    r = out.results[0]
    assert r["rank"] == 1 and r["score"] == 10.0 and r["volume_ratio"] == 3.0 and r["rsi"] > 50
    assert r["pe"] == 15.0 and r["yahoo_symbol"] == "AAA.NS"
    assert sorted(f.fund_calls) == ["AAA.NS", "CCC.NS"]
    assert out.funnel["universe"] == 4 and out.funnel["technical_pass"] == 2
    assert out.funnel["scored"] == 2 and out.funnel["score_pass"] == 1


def test_thresholds_are_respected():
    out = run_scan(ScanParams(market="NSE", min_score=0, volume_multiple=1.0, rsi_min=0), _fetcher())
    # equal scores (10) tie-break on volume ratio: DDD 5x, AAA 3x, BBB 1.5x; weak CCC last
    assert [r["ticker"] for r in out.results] == ["DDD", "AAA", "BBB", "CCC"]
    scores = [r["score"] for r in out.results]
    assert scores == sorted(scores, reverse=True)


def test_us_scans_only_given_tickers():
    f = FakeFetcher(price_map={"MSFT": bars(last_volume_mult=3)}, fund_map={"MSFT": great_raw(currency="USD")})
    out = run_scan(ScanParams(market="US", tickers=("msft", "NOPE")), f)
    assert [r["ticker"] for r in out.results] == ["MSFT"]
    assert out.funnel["universe"] == 2 and out.funnel["missing_prices"] == ["NOPE"]


def test_cache_is_used_before_fetching():
    f = _fetcher()
    cached = {"AAA.NS": {"raw": great_raw(name="Cached"), "fetched_at": None}}
    out = run_scan(ScanParams(market="NSE"), f, cache_get=lambda s: cached.get(s))
    assert out.results[0]["name"] == "Cached"
    assert "AAA.NS" not in f.fund_calls


def test_execute_persists_results_and_cache():
    run = repository.create_run("NSE", ScanParams(market="NSE").to_dict(), "MANUAL", "op")
    service.execute(run["scan_id"], ScanParams(market="NSE"), fetcher=_fetcher())
    done = repository.get_run(run["scan_id"])
    assert done["status"] == "COMPLETED" and done["result_count"] == 1
    assert done["results"][0]["ticker"] == "AAA"
    assert repository.cache_get("AAA.NS", ttl_days=7)["raw"]["name"] == "Great Co"
    assert repository.latest_completed("NSE")["scan_id"] == run["scan_id"]


def test_execute_failure_is_recorded():
    class Boom(FakeFetcher):
        def universe_nse(self):
            raise RuntimeError("nse down")

    run = repository.create_run("NSE", {}, "MANUAL", None)
    service.execute(run["scan_id"], ScanParams(market="NSE"), fetcher=Boom())
    r = repository.get_run(run["scan_id"])
    assert r["status"] == "FAILED" and "nse down" in r["error"]


def test_recover_interrupted_marks_failed():
    run = repository.create_run("NSE", {}, "MANUAL", None)
    repository.update_run(run["scan_id"], status="RUNNING")
    assert service.recover_interrupted() == 1
    assert repository.get_run(run["scan_id"])["error"].startswith("INTERRUPTED")


def test_due_markets(monkeypatch):
    monkeypatch.setenv("STOCKS_RESEARCH_US_WATCHLIST", "AAPL,MSFT")
    s = load_settings()
    ist = service.IST
    wed_1700 = datetime(2026, 12, 2, 17, 0, tzinfo=ist)
    assert service.due_markets(wed_1700, s, set()) == ["NSE", "US"]
    assert service.due_markets(wed_1700, s, {"NSE", "US"}) == []
    assert service.due_markets(datetime(2026, 12, 2, 15, 0, tzinfo=ist), s, set()) == ["US"]
    sat_1700 = datetime(2026, 12, 5, 17, 0, tzinfo=ist)
    assert service.due_markets(sat_1700, s, set()) == ["US"]           # US Friday session
    mon_0400 = datetime(2026, 12, 7, 4, 0, tzinfo=ist)
    assert service.due_markets(mon_0400, s, set()) == []                # no US session on Sunday
    monkeypatch.setenv("STOCKS_RESEARCH_US_WATCHLIST", "")
    assert service.due_markets(wed_1700, load_settings(), set()) == ["NSE"]


def test_run_due_scans_once_per_day(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_get_executor", lambda: type("E", (), {"submit": lambda self, fn, *a: calls.append(a)})())
    now = datetime(2026, 12, 2, 16, 30, tzinfo=service.IST)
    assert service.run_due_scans(now) == ["NSE"]
    repository.update_run(calls[0][0], status="COMPLETED")
    assert service.run_due_scans(now) == []


def test_nse_custom_list_show_all_marks_each_rule():
    f = _fetcher()
    p = ScanParams(market="NSE", universe="CUSTOM", tickers=("aaa", "BBB.NS", "CCC", "ZZZ"), show_all=True)
    out = run_scan(p, f)
    tickers = [r["ticker"] for r in out.results]
    assert tickers[0] == "AAA" and out.results[0]["passed_all"] is True
    assert set(tickers) == {"AAA", "BBB", "CCC"}          # ZZZ has no prices -> reported, not listed
    assert out.funnel["missing_prices"] == ["ZZZ"]
    bbb = next(r for r in out.results if r["ticker"] == "BBB")
    assert bbb["passes"] == {"volume": False, "rsi": True, "score": True} and not bbb["passed_all"]
    ccc = next(r for r in out.results if r["ticker"] == "CCC")
    assert ccc["passes"]["score"] is False
    assert out.funnel["score_pass"] == 1
    assert "DDD.NS" not in f.fund_calls                    # Nifty 500 list never loaded


def test_show_all_lists_stock_without_fundamentals():
    f = _fetcher()
    f.fund_map.pop("BBB.NS")
    out = run_scan(ScanParams(market="NSE", universe="CUSTOM", tickers=("BBB",), show_all=True), f)
    assert out.results[0]["band"] == "No data" and out.results[0]["passed_all"] is False


def test_show_all_is_ignored_for_full_nifty500():
    f = _fetcher()
    out = run_scan(ScanParams(market="NSE", show_all=True), f)
    assert [r["ticker"] for r in out.results] == ["AAA"]
    assert sorted(f.fund_calls) == ["AAA.NS", "CCC.NS"]


def test_symbol_search_filters_and_falls_back():
    from trading.stocks_research.fetchers import filter_search_quotes, match_universe
    quotes = [
        {"symbol": "RELIANCE.NS", "longname": "Reliance Industries Limited", "exchange": "NSI", "quoteType": "EQUITY"},
        {"symbol": "RELIANCE.BO", "longname": "Reliance Industries Limited", "exchange": "BSE", "quoteType": "EQUITY"},
        {"symbol": "RELI", "shortname": "Reliance Global", "exchange": "NCM", "quoteType": "EQUITY"},
        {"symbol": "RELX", "shortname": "RELX opt", "exchange": "NYQ", "quoteType": "OPTION"},
    ]
    assert [q["ticker"] for q in filter_search_quotes(quotes, "NSE")] == ["RELIANCE"]
    assert [q["ticker"] for q in filter_search_quotes(quotes, "US")] == ["RELI"]
    rows = [{"symbol": "RELIANCE", "name": "Reliance Industries Ltd."}, {"symbol": "TCS", "name": "Tata Consultancy"},
            {"symbol": "TATASTEEL", "name": "Tata Steel Ltd."}]
    assert [r["ticker"] for r in match_universe(rows, "tata")] == ["TATASTEEL", "TCS"]
    assert [r["ticker"] for r in match_universe(rows, "rel")] == ["RELIANCE"]
