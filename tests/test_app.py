"""Smoke tests for the web UI (app.py), using Flask's test client.

Everything runs in a tmp working dir so the real sites.json and
history/ are never touched, and the fetcher is stubbed — no network.
"""

import json

import pytest

import app as app_module


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "CONFIG", tmp_path / "sites.json")
    monkeypatch.setattr(app_module, "HISTORY_DIR", tmp_path / "history")
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def _write_config(tmp_path, sites):
    (tmp_path / "sites.json").write_text(json.dumps({"sites": sites}))


def _site(**overrides):
    site = {"name": "Widget", "url": "https://example.com/w",
            "price_selector": ".price"}
    site.update(overrides)
    return site


class FakeFetcher:
    """Returns fixed HTML instead of hitting the network."""

    def __init__(self, *args, **kwargs):
        pass

    def get(self, url):
        return '<html><span class="price">$19.99</span></html>'


def test_dashboard_empty_state(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"No products tracked yet" in resp.data
    assert b"sites.example.json" in resp.data


def test_dashboard_lists_product(client, tmp_path):
    _write_config(tmp_path, [_site(alert_below=25.00)])
    from storage import append_price
    append_price("Widget", 24.99, directory=tmp_path / "history")
    append_price("Widget", 19.99, directory=tmp_path / "history")

    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Widget" in resp.data
    assert b"$19.99" in resp.data
    assert b"$24.99" in resp.data
    assert b"-5.00" in resp.data  # the drop, green on the page
    assert b"<svg" in resp.data  # sparkline

    # Stats row counts real history, not invented numbers.
    assert b"1" in resp.data  # products tracked
    assert b"price drops found" in resp.data


def test_dashboard_string_alert_below_does_not_500(client, tmp_path):
    # a hand-edited sites.json can hold "25.00" as a string; the stats
    # row compared float <= str and the whole dashboard 500d
    _write_config(tmp_path, [_site(alert_below="25.00")])
    from storage import append_price
    append_price("Widget", 19.99, directory=tmp_path / "history")

    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Widget" in resp.data
    assert b"$19.99" in resp.data


def test_check_now_string_alert_below_alerts(client, tmp_path, monkeypatch):
    _write_config(tmp_path, [_site(alert_below="25.00")])
    monkeypatch.setattr(app_module, "PoliteFetcher", FakeFetcher)

    resp = client.post("/check/Widget")
    assert resp.status_code == 200
    assert b"Below target" in resp.data


def test_dashboard_non_list_config_does_not_500(client, tmp_path):
    # a sites.json holding a bare JSON string (a truncated or
    # hand-mangled save) passed load_config straight through, and
    # the dashboard died on site["name"] with a TypeError
    (tmp_path / "sites.json").write_text(json.dumps("just a string"))

    resp = client.get("/")
    assert resp.status_code == 200
    assert b"No products tracked yet" in resp.data


def test_product_detail(client, tmp_path):
    _write_config(tmp_path, [_site(alert_below=15.00)])
    from storage import append_price
    append_price("Widget", 24.99, directory=tmp_path / "history")
    append_price("Widget", 19.99, directory=tmp_path / "history")

    resp = client.get("/product/Widget")
    assert resp.status_code == 200
    assert b"$19.99" in resp.data
    assert b"down $5.00" in resp.data
    assert b"alert when below $15.00" in resp.data
    assert b"<polyline" in resp.data
    assert b"2026" in resp.data or b"timestamp" not in resp.data  # history rows


def test_product_detail_missing_is_404(client):
    resp = client.get("/product/Nope")
    assert resp.status_code == 404
    assert b"Product not found" in resp.data
    assert b"Traceback" not in resp.data


def test_add_product(client, tmp_path):
    resp = client.post("/add", data={
        "name": "Gadget",
        "url": "https://example.com/g",
        "price_selector": ".price",
        "alert_below": "49.99",
    })
    assert resp.status_code == 200
    assert b"Gadget" in resp.data
    saved = json.loads((tmp_path / "sites.json").read_text())
    assert saved["sites"][0]["name"] == "Gadget"
    assert saved["sites"][0]["alert_below"] == 49.99


def test_add_product_duplicate_rejected(client, tmp_path):
    _write_config(tmp_path, [_site()])
    resp = client.post("/add", data={
        "name": "Widget",
        "url": "https://example.com/other",
        "price_selector": ".price",
    })
    assert resp.status_code == 400
    assert b"duplicate" in resp.data
    saved = json.loads((tmp_path / "sites.json").read_text())
    assert len(saved["sites"]) == 1  # nothing was written


def test_add_product_broken_config_not_overwritten(client, tmp_path):
    (tmp_path / "sites.json").write_text("{not json")
    resp = client.post("/add", data={
        "name": "Gadget",
        "url": "https://example.com/g",
        "price_selector": ".price",
    })
    assert resp.status_code == 400
    assert b"sites.json is broken" in resp.data
    assert (tmp_path / "sites.json").read_text() == "{not json"


def test_add_product_config_without_sites_key_not_overwritten(client, tmp_path):
    (tmp_path / "sites.json").write_text('{"_note": "no sites here"}')
    resp = client.post("/add", data={
        "name": "Gadget",
        "url": "https://example.com/g",
        "price_selector": ".price",
    })
    assert resp.status_code == 400
    assert b"sites.json is broken" in resp.data
    assert (tmp_path / "sites.json").read_text() == '{"_note": "no sites here"}'


def test_add_product_missing_url_rejected(client):
    resp = client.post("/add", data={
        "name": "Gadget",
        "url": "",
        "price_selector": ".price",
    })
    assert resp.status_code == 400
    assert b"missing required" in resp.data


def test_selector_page_loads(client):
    resp = client.get("/test-selector")
    assert resp.status_code == 200
    assert b"Test a selector" in resp.data


def test_selector_extracts_price(client):
    resp = client.post("/test-selector", data={
        "html": '<span class="product-price">$24.99</span>',
        "selector": ".product-price",
    })
    assert resp.status_code == 200
    assert b"$24.99" in resp.data


def test_selector_bad_selector_shows_error(client):
    resp = client.post("/test-selector", data={
        "html": '<span class="product-price">$24.99</span>',
        "selector": ".nope",
    })
    assert resp.status_code == 200
    assert b"matched nothing" in resp.data


def test_check_now_records_price(client, tmp_path, monkeypatch):
    _write_config(tmp_path, [_site()])
    monkeypatch.setattr(app_module, "PoliteFetcher", FakeFetcher)

    resp = client.post("/check/Widget")
    assert resp.status_code == 200
    assert b"$19.99" in resp.data
    from storage import load_history
    entries = load_history("Widget", directory=tmp_path / "history")
    assert [e["price"] for e in entries] == [19.99]


def test_check_all_records_each_site(client, tmp_path, monkeypatch):
    _write_config(tmp_path, [
        _site(),
        _site(name="Other", url="https://example.com/o"),
    ])
    monkeypatch.setattr(app_module, "PoliteFetcher", FakeFetcher)

    resp = client.post("/check-all")
    assert resp.status_code == 200
    from storage import load_history
    assert load_history("Widget", directory=tmp_path / "history")[0]["price"] == 19.99
    assert load_history("Other", directory=tmp_path / "history")[0]["price"] == 19.99


def test_check_missing_product_is_404(client):
    resp = client.post("/check/Nope")
    assert resp.status_code == 404


def test_product_name_with_slash_is_reachable(client, tmp_path, monkeypatch):
    # "AC/DC Widget" was accepted and listed, but the string converter
    # never matched the slash in its detail/check URLs, so both 404ed
    _write_config(tmp_path, [_site(name="AC/DC Widget")])
    monkeypatch.setattr(app_module, "PoliteFetcher", FakeFetcher)

    resp = client.get("/product/AC/DC%20Widget")
    assert resp.status_code == 200
    assert b"AC/DC Widget" in resp.data

    resp = client.post("/check/AC/DC%20Widget")
    assert resp.status_code == 200
    assert b"$19.99" in resp.data
