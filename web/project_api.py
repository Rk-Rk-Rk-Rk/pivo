"""Внешние данные для веб-приложения. Веб-сервер здесь не создаётся."""

import os
from decimal import Decimal, InvalidOperation

import requests

MODE = os.getenv("API_MODE", "demo")

CBR_DAILY_URL = "https://www.cbr-xml-daily.ru/daily_json.js"
CBR_SOURCE_NAME = "ЦБ РФ (cbr-xml-daily.ru)"
CBR_SOURCE_URL = "https://www.cbr-xml-daily.ru/"
CBR_SAMPLE = {"Date": "2026-12-15T11:30:00+03:00", "Valute": {"USD": {"Value": 95.0}}}


def get_json(url, params, sample):
    if MODE == "demo":
        return sample
    if MODE == "offline":
        raise requests.Timeout()
    if MODE != "live":
        raise ValueError("Проверьте API_MODE")
    result = requests.get(url, params=params, timeout=4)
    result.raise_for_status()
    return result.json()


def _error_message(exc: Exception) -> str:
    if isinstance(exc, requests.Timeout):
        return "Время ожидания истекло. Повторите позже."
    if isinstance(exc, (KeyError, ValueError, TypeError, InvalidOperation)):
        return "Дополнительные данные недоступны."
    if isinstance(exc, requests.RequestException):
        return "Нет связи с внешним сервисом."
    raise exc


def load_extra(provider, *args):
    try:
        text, source, url = provider(*args)
        return dict(
            text=text,
            source=source,
            url=url,
            demo=MODE == "demo",
            error=None,
        )
    except (
        requests.Timeout,
        requests.RequestException,
        KeyError,
        ValueError,
        TypeError,
        InvalidOperation,
    ) as exc:
        return {"error": _error_message(exc)}


def _fetch_cbr_usd_rate() -> tuple[Decimal, str]:
    data = get_json(CBR_DAILY_URL, {}, CBR_SAMPLE)
    raw_date = data["Date"]
    if not isinstance(raw_date, str) or len(raw_date.strip()) < 10:
        raise ValueError()
    date_str = raw_date.strip()[:10]
    raw_rate = data["Valute"]["USD"]["Value"]
    if isinstance(raw_rate, bool) or raw_rate is None:
        raise ValueError()
    rate = Decimal(str(raw_rate))
    if not rate.is_finite() or not 0 < rate < 10000:
        raise ValueError()
    return rate, date_str


def usd_rate():
    rate, date_str = _fetch_cbr_usd_rate()
    text = f"1 USD = {rate:.2f} ₽ (курс ЦБ РФ на {date_str})"
    return text, CBR_SOURCE_NAME, CBR_SOURCE_URL


def load_usd_rate():
    try:
        rate, date_str = _fetch_cbr_usd_rate()
        return {
            "rate": float(rate),
            "date": date_str,
            "demo": MODE == "demo",
            "error": None,
        }
    except (
        requests.Timeout,
        requests.RequestException,
        KeyError,
        ValueError,
        TypeError,
        InvalidOperation,
    ) as exc:
        return {
            "rate": None,
            "date": None,
            "demo": MODE == "demo",
            "error": _error_message(exc),
        }


def price_rub_usd(price_rub):
    amount = Decimal(str(price_rub))
    if not amount.is_finite() or not 0 <= amount <= 10**12:
        raise ValueError()
    rate, date_str = _fetch_cbr_usd_rate()
    usd = amount / rate
    text = f"≈ {usd:.2f} USD (курс ЦБ РФ {rate:.2f} ₽ на {date_str})"
    return text, CBR_SOURCE_NAME, CBR_SOURCE_URL


def weather(lat, lon):
    lat, lon = float(lat), float(lon)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError()
    data = get_json(
        "https://api.open-meteo.com/v1/forecast",
        {"latitude": lat, "longitude": lon, "current": "temperature_2m"},
        {"current": {"temperature_2m": 0.0}},
    )
    temp = data["current"]["temperature_2m"]
    if type(temp) not in (int, float):
        raise ValueError()
    return f"{temp} °C", "Open-Meteo", "https://open-meteo.com/"


def price_usd(price_eur):
    amount = Decimal(str(price_eur))
    if not amount.is_finite() or not 0 <= amount <= 10**12:
        raise ValueError()
    data = get_json(
        "https://api.frankfurter.dev/v2/rate/eur/usd",
        {},
        {"rate": 1.1, "date": "2025-01-15"},
    )
    rate = Decimal(str(data["rate"]))
    if not rate.is_finite() or not 0 < rate < 1000:
        raise ValueError()
    text = f"≈ {amount * rate:.2f} USD ({data['date']})"
    return text, "Frankfurter", "https://frankfurter.dev/"


def book(title):
    if not isinstance(title, str) or not title.strip():
        raise ValueError()
    data = get_json(
        "https://openlibrary.org/search.json",
        {"title": title.strip()[:120], "limit": 1, "fields": "title,first_publish_year"},
        {"docs": [{"title": "Учебный пример", "first_publish_year": 2018}]},
    )
    docs = data["docs"]
    if not isinstance(docs, list):
        raise ValueError()
    if docs:
        row = docs[0]
        if not isinstance(row, dict):
            raise ValueError()
        year = row.get("first_publish_year") or "год неизвестен"
        text = f"Первое совпадение — {row['title']} ({year})"
    else:
        text = "Совпадений не найдено."
    return text, "Open Library", "https://openlibrary.org/"
