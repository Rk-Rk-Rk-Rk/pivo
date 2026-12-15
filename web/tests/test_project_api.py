"""Модульные тесты для модуля внешнего API web/project_api.py."""

from __future__ import annotations

from unittest.mock import patch

import pytest
import requests

from web import project_api as api


@pytest.fixture()
def live_mock_get():
    with patch.object(api, "MODE", "live"), patch("web.project_api.requests.get") as m:
        yield m


def test_demo_mode(live_mock_get):
    with patch.object(api, "MODE", "demo"):
        cases = (
            (api.usd_rate, (), "1 USD = 95.00"),
            (api.price_rub_usd, ("475",), "5.00 USD"),
            (api.weather, (56.85, 53.2), "0.0 °C"),
            (api.price_usd, ("20",), "22.00 USD"),
            (api.book, ("Python",), "Учебный пример"),
        )
        for fn, args, expected in cases:
            result = api.load_extra(fn, *args)
            assert result["error"] is None
            assert result["demo"] is True
            assert expected in result["text"]
        rate_info = api.load_usd_rate()
        assert rate_info == {
            "rate": 95.0,
            "date": "2026-12-15",
            "demo": True,
            "error": None,
        }
    live_mock_get.assert_not_called()


def test_offline_mode(live_mock_get):
    with patch.object(api, "MODE", "offline"):
        for fn, args in ((api.usd_rate, ()), (api.price_rub_usd, (600,)), (api.price_usd, (25,))):
            res = api.load_extra(fn, *args)
            assert "истекло" in res["error"]
        rate_info = api.load_usd_rate()
        assert rate_info["rate"] is None
        assert rate_info["demo"] is False
        assert "истекло" in rate_info["error"]
    live_mock_get.assert_not_called()


def test_usd_rate_live_mock(live_mock_get):
    live_mock_get.return_value.json.return_value = {
        "Date": "2026-12-15T11:30:00+03:00",
        "Valute": {"USD": {"Value": 88.25}},
    }
    res = api.load_extra(api.usd_rate)
    assert res["error"] is None
    assert res["demo"] is False
    assert res["source"] == "ЦБ РФ (cbr-xml-daily.ru)"
    assert res["text"] == "1 USD = 88.25 ₽ (курс ЦБ РФ на 2026-12-15)"

    rate_info = api.load_usd_rate()
    assert rate_info == {
        "rate": 88.25,
        "date": "2026-12-15",
        "demo": False,
        "error": None,
    }


def test_price_rub_usd_live_mock(live_mock_get):
    live_mock_get.return_value.json.return_value = {
        "Date": "2026-12-15T11:30:00+03:00",
        "Valute": {"USD": {"Value": 92.5}},
    }
    res = api.load_extra(api.price_rub_usd, "462.50")
    assert res["error"] is None
    assert res["demo"] is False
    assert res["source"] == "ЦБ РФ (cbr-xml-daily.ru)"
    assert res["url"] == "https://www.cbr-xml-daily.ru/"
    assert res["text"] == "≈ 5.00 USD (курс ЦБ РФ 92.50 ₽ на 2026-12-15)"
    assert live_mock_get.call_args.kwargs["timeout"] == 4
    live_mock_get.return_value.raise_for_status.assert_called_once()


def test_standard_providers_live_mock(live_mock_get):
    live_mock_get.return_value.json.return_value = {"current": {"temperature_2m": 0}}
    w = api.load_extra(api.weather, 56.85, 53.2)
    assert w["text"] == "0 °C"
    assert w["demo"] is False
    assert live_mock_get.call_args.kwargs["params"]["latitude"] == 56.85

    live_mock_get.return_value.json.return_value = {"rate": 1.2, "date": "2025-01-15"}
    p = api.load_extra(api.price_usd, "10.10")
    assert p["text"] == "≈ 12.12 USD (2025-01-15)"

    live_mock_get.return_value.json.return_value = {"docs": [{"title": "Python"}]}
    b = api.load_extra(api.book, "Python")
    assert "год неизвестен" in b["text"]

    live_mock_get.return_value.json.return_value = {"docs": []}
    b2 = api.load_extra(api.book, "ABC")
    assert "не найдено" in b2["text"]


def test_invalid_inputs_do_not_call_http(live_mock_get):
    bad_cases = (
        (api.price_rub_usd, ("NaN",)),
        (api.price_rub_usd, ("-5",)),
        (api.price_rub_usd, ("10000000000000",)),
        (api.weather, (100, 40)),
        (api.book, ("",)),
        (api.price_usd, ("NaN",)),
        (api.price_usd, ("-5",)),
    )
    for fn, args in bad_cases:
        assert api.load_extra(fn, *args)["error"]
    live_mock_get.assert_not_called()


def test_null_and_missing_fields(live_mock_get):
    bad_payloads = (
        (api.price_rub_usd, (100,), {"Date": "2026-12-15", "Valute": {"USD": {"Value": None}}}),
        (api.price_rub_usd, (100,), {"Date": "2026-12-15", "Valute": {"USD": {"Value": 0}}}),
        (api.price_rub_usd, (100,), {"Date": "2026-12-15", "Valute": {"USD": {"Value": True}}}),
        (api.price_rub_usd, (100,), {"Valute": {}}),
        (api.price_rub_usd, (100,), {}),
        (api.weather, (1, 2), {"current": {"temperature_2m": None}}),
        (api.price_usd, (1,), {}),
    )
    for fn, args, payload in bad_payloads:
        live_mock_get.return_value.json.return_value = payload
        assert api.load_extra(fn, *args)["error"] == "Дополнительные данные недоступны."


def test_http_error_and_timeout(live_mock_get):
    live_mock_get.return_value.raise_for_status.side_effect = requests.HTTPError()
    err = api.load_extra(api.price_rub_usd, 600)
    assert err["error"] == "Нет связи с внешним сервисом."
    err_rate = api.load_usd_rate()
    assert err_rate["rate"] is None
    assert err_rate["error"] == "Нет связи с внешним сервисом."
    live_mock_get.return_value.json.assert_not_called()

    live_mock_get.return_value.raise_for_status.side_effect = None
    live_mock_get.side_effect = requests.Timeout()
    err_to = api.load_extra(api.price_rub_usd, 600)
    assert "истекло" in err_to["error"]
    err_rate_to = api.load_usd_rate()
    assert "истекло" in err_rate_to["error"]
