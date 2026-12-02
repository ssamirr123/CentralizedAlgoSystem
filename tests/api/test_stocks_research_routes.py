from __future__ import annotations

import pytest

from trading.stocks_research import service
from tests.stocks_research.fakes import FakeFetcher, bars, great_raw


@pytest.fixture(autouse=True)
def _inline_fake(monkeypatch):
    fake = FakeFetcher(
        universe=[{"symbol": "AAA", "name": "Aaa Industries", "industry": "X"}],
        price_map={"AAA.NS": bars(last_volume_mult=3), "MSFT": bars(last_volume_mult=3)},
        fund_map={"AAA.NS": great_raw(), "MSFT": great_raw(currency="USD")},
    )
    service.set_fetcher_factory(lambda: fake)

    class Inline:
        def submit(self, fn, *a):
            fn(*a)

    monkeypatch.setattr(service, "_get_executor", lambda: Inline())
    yield
    from trading.stocks_research.fetchers import YFinanceFetcher
    service.set_fetcher_factory(YFinanceFetcher)


def test_requires_auth(client):
    assert client.get("/api/stocks-research/config").status_code in (401, 403)


def test_config(client, bearer):
    r = client.get("/api/stocks-research/config", headers=bearer(role="viewer"))
    assert r.status_code == 200
    body = r.json()
    assert body["defaults"] == {"min_score": 6.5, "volume_multiple": 2.0, "rsi_min": 50.0, "top_n": 50}
    assert {m["id"] for m in body["markets"]} == {"NSE", "US"}


def test_nse_scan_end_to_end(client, bearer):
    h = bearer(role="viewer")
    r = client.post("/api/stocks-research/scans", json={"market": "nse"}, headers=h)
    assert r.status_code == 202, r.text
    scan_id = r.json()["run"]["scan_id"]
    got = client.get(f"/api/stocks-research/scans/{scan_id}", headers=h).json()
    assert got["status"] == "COMPLETED"
    assert got["results"][0]["ticker"] == "AAA" and got["results"][0]["score"] == 10.0
    latest = client.get("/api/stocks-research/scans/latest", params={"market": "NSE"}, headers=h).json()
    assert latest["scan_id"] == scan_id
    hist = client.get("/api/stocks-research/scans", headers=h).json()
    assert hist[0]["scan_id"] == scan_id and hist[0]["results"] is None


def test_us_scan_needs_tickers_and_validates(client, bearer):
    h = bearer(role="viewer")
    assert client.post("/api/stocks-research/scans", json={"market": "US"}, headers=h).status_code == 422
    assert client.post("/api/stocks-research/scans", json={"market": "US", "tickers": ["MS FT;"]},
                       headers=h).status_code == 422
    r = client.post("/api/stocks-research/scans", json={"market": "US", "tickers": ["msft, msft"]}, headers=h)
    assert r.status_code == 202
    assert r.json()["run"]["params"]["tickers"] == ["MSFT"]


def test_unknown_market_and_missing_scan(client, bearer):
    h = bearer(role="viewer")
    assert client.post("/api/stocks-research/scans", json={"market": "LSE"}, headers=h).status_code == 422
    assert client.get("/api/stocks-research/scans/nope", headers=h).status_code == 404


def test_nse_custom_search_scan_lists_every_stock(client, bearer):
    h = bearer(role="viewer")
    assert client.post("/api/stocks-research/scans", json={"market": "NSE", "universe": "CUSTOM"},
                       headers=h).status_code == 422
    r = client.post("/api/stocks-research/scans",
                    json={"market": "NSE", "universe": "custom", "tickers": ["aaa"], "show_all": True}, headers=h)
    assert r.status_code == 202, r.text
    run = r.json()["run"]
    assert run["params"]["universe"] == "CUSTOM" and run["params"]["show_all"] is True
    got = client.get(f"/api/stocks-research/scans/{run['scan_id']}", headers=h).json()
    assert got["results"][0]["ticker"] == "AAA" and got["results"][0]["passes"]["volume"] is True


def test_symbol_search(client, bearer):
    from trading.stocks_research import service as svc
    svc._SEARCH_CACHE.clear()
    h = bearer(role="viewer")
    r = client.get("/api/stocks-research/search", params={"q": "zzz", "market": "NSE"}, headers=h)
    assert r.status_code == 200 and r.json() == []
    r = client.get("/api/stocks-research/search", params={"q": "aaa ind", "market": "NSE"}, headers=h)
    assert [x["ticker"] for x in r.json()] == ["AAA"]      # matched by company name
    r = client.get("/api/stocks-research/search", params={"q": "aaa", "market": "NSE"}, headers=h)
    assert [x["ticker"] for x in r.json()] == ["AAA"]
    r = client.get("/api/stocks-research/search", params={"q": "micro", "market": "US"}, headers=h)
    assert r.json()[0]["name"] == "Microsoft Corporation"
    assert client.get("/api/stocks-research/search", params={"q": "x", "market": "NSE"}, headers=h).json() == []
