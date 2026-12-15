"""Комплексные интеграционные тесты Flask-приложения на временной копии BeerShop.accdb."""

from __future__ import annotations

import concurrent.futures
import datetime
import gc
import hashlib
import os
import shutil
import threading
import urllib.request
from decimal import Decimal
from unittest.mock import patch

import pytest
from werkzeug.serving import make_server

from web import project_api
from web.app import create_app
from web.db import AccessDb
from web.services import DB_TABLES, SAVED_QUERIES

MAIN_DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "database", "BeerShop.accdb")
)


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


@pytest.fixture(scope="session", autouse=True)
def main_db_initial_sha256() -> str:
    """Фиксирует SHA256 основной БД до запуска всех тестов."""
    return _file_sha256(MAIN_DB_PATH)


@pytest.fixture()
def temp_db_path(tmp_path):
    """Создает изолированную временную копию BeerShop.accdb и удаляет её после теста."""
    dst = tmp_path / "BeerShop_test.accdb"
    shutil.copy2(MAIN_DB_PATH, dst)
    yield str(dst)
    gc.collect()
    if dst.exists():
        dst.unlink()


@pytest.fixture()
def app(temp_db_path):
    application = create_app(
        {
            "TESTING": True,
            "DB_PATH": temp_db_path,
            "SECRET_KEY": "test-secret-key",
        }
    )
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def db(temp_db_path):
    return AccessDb(temp_db_path)


# ----------------------------------------------------------------------
# 1. Проверка доступности всех страниц, 12 таблиц и 7 сохраненных запросов
# ----------------------------------------------------------------------


def test_all_get_pages_return_200(client):
    urls = [
        "/",
        "/pos",
        "/pos?category_id=1&q=Жигул&order_status=Выдан",
        "/orders",
        "/orders?status=Выдан",
        "/orders/1",
        "/taps",
        "/taps?edit=1",
        "/warehouse",
        "/warehouse?low_only=1&q=Кальмар",
        "/warehouse?edit_stock=1&edit_tc=1",
        "/supplies",
        "/directories",
        "/directories/products",
        "/directories/products?edit=1",
        "/directories/categories",
        "/directories/suppliers",
        "/directories/employees",
        "/directories/customers",
        "/database",
        "/database?table=order_items&all=1",
        "/reports",
    ]
    for url in urls:
        resp = client.get(url)
        assert resp.status_code == 200, f"GET {url} вернул {resp.status_code}"
        body = resp.get_data(as_text=True)
        assert "Магазин разливного пива и шаурмы" in body


def test_database_browser_all_tables_and_saved_queries(client):
    for tbl in DB_TABLES:
        resp = client.get(f"/database?table={tbl['name']}")
        assert resp.status_code == 200
        assert tbl["name"] in resp.get_data(as_text=True)

    for qry in SAVED_QUERIES:
        resp = client.get(f"/database?query={qry['name']}")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert qry["name"] in body
        assert "Запрос вернул" not in body or qry["name"] == "qry_LowStock"


# ----------------------------------------------------------------------
# 2. Касса (POS): 18+ проверка, транзакционное списание крана/техкарт/бонусов
# ----------------------------------------------------------------------


def test_pos_18_plus_checks_and_non_alcohol_pass(client, db):
    before_orders = db.query_scalar("SELECT COUNT(*) FROM [orders]")
    before_tap1 = db.query_scalar("SELECT [remaining_volume_l] FROM [taps] WHERE [tap_id] = 1")

    # Добавляем пиво (Жигулевское, product_id=1, кран 1, 1.5 л)
    resp = client.post(
        "/pos/cart/add",
        data={"product_id": "1", "tap_id": "1", "quantity": "1.5"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    # 1) Несовершеннолетний покупатель (customer_id=5, Белов Артем, 2012 г.р.) -> БЛОК даже при confirm_18=1
    resp_minor = client.post(
        "/pos/checkout",
        data={
            "employee_id": "3",
            "customer_id": "5",
            "payment_method": "Карта",
            "confirm_18": "1",
        },
        follow_redirects=True,
    )
    assert resp_minor.status_code == 200
    assert "менее 18 лет" in resp_minor.get_data(as_text=True)
    assert db.query_scalar("SELECT COUNT(*) FROM [orders]") == before_orders

    # 2) Анонимный покупатель без галочки confirm_18 -> БЛОК
    resp_anon = client.post(
        "/pos/checkout",
        data={
            "employee_id": "3",
            "customer_id": "",
            "payment_method": "Наличные",
        },
        follow_redirects=True,
    )
    assert resp_anon.status_code == 200
    assert "подтвердите возраст" in resp_anon.get_data(as_text=True).lower()
    assert db.query_scalar("SELECT COUNT(*) FROM [orders]") == before_orders
    assert db.query_scalar("SELECT [remaining_volume_l] FROM [taps] WHERE [tap_id] = 1") == before_tap1

    # 2b) Анонимный покупатель С галочкой confirm_18=1 -> УСПЕХ
    resp_anon_ok = client.post(
        "/pos/checkout",
        data={
            "employee_id": "3",
            "customer_id": "",
            "payment_method": "Наличные",
            "confirm_18": "1",
        },
        follow_redirects=True,
    )
    assert resp_anon_ok.status_code == 200
    assert "успешно оформлен" in resp_anon_ok.get_data(as_text=True)
    assert db.query_scalar("SELECT COUNT(*) FROM [orders]") == before_orders + 1

    # 3) Новая корзина: продаем безалкогольную шаурму несовершеннолетнему без confirm_18 -> УСПЕХ
    client.post("/pos/cart/clear", follow_redirects=True)
    client.post(
        "/pos/cart/add",
        data={"product_id": "10", "quantity": "1"},
        follow_redirects=True,
    )
    resp_shawarma = client.post(
        "/pos/checkout",
        data={
            "employee_id": "3",
            "customer_id": "5",
            "payment_method": "Наличные",
        },
        follow_redirects=True,
    )
    assert resp_shawarma.status_code == 200
    assert "успешно оформлен" in resp_shawarma.get_data(as_text=True)
    assert db.query_scalar("SELECT COUNT(*) FROM [orders]") == before_orders + 2


def test_pos_preset_volumes_and_custom_quantity(client):
    # 1) Быстрые пресеты 0.5, 1, 1.5 (при пустом поле quantity)
    for preset in ("0.5", "1", "1.5"):
        r = client.post(
            "/pos/cart/add",
            data={"product_id": "1", "tap_id": "1", "preset_qty": preset, "quantity": ""},
            follow_redirects=True,
        )
        assert r.status_code == 200
        assert "Позиция добавлена в текущий чек." in r.get_data(as_text=True)

    # 2) Своё число 2.2 (без preset_qty) -> итого 0.5 + 1 + 1.5 + 2.2 = 5.2 л * 160 = 832.00 ₽
    r_custom = client.post(
        "/pos/cart/add",
        data={"product_id": "1", "tap_id": "1", "quantity": "2.2"},
        follow_redirects=True,
    )
    assert r_custom.status_code == 200
    body_custom = r_custom.get_data(as_text=True)
    assert "5.2 л" in body_custom
    assert "832.00 ₽" in body_custom

    # 3) Пустое quantity без пресета -> ошибка валидации, корзина не меняется
    r_empty = client.post(
        "/pos/cart/add",
        data={"product_id": "1", "tap_id": "1", "quantity": ""},
        follow_redirects=True,
    )
    assert r_empty.status_code == 200
    body_empty = r_empty.get_data(as_text=True)
    assert "Укажите число для поля" in body_empty
    assert "832.00 ₽" in body_empty


def test_pos_full_transactional_checkout_deducts_tap_stock_and_updates_bonuses(client, db):
    tap1_before = float(db.query_scalar("SELECT [remaining_volume_l] FROM [taps] WHERE [tap_id] = 1"))
    chicken_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 10"))
    lavash_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 12"))
    pet1_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 18"))
    bonus_before = int(db.query_scalar("SELECT [bonus_points] FROM [customers] WHERE [customer_id] = 1"))

    # Попытка добавить больше остатка на кране -> отклонена
    resp_over = client.post(
        "/pos/cart/add",
        data={"product_id": "1", "tap_id": "1", "quantity": str(tap1_before + 5)},
        follow_redirects=True,
    )
    assert "недостаточно пива" in resp_over.get_data(as_text=True).lower()

    # Добавляем пиво (2.0 л * 160 = 320), шаурму классическую (1 шт * 280 = 280), ПЭТ 1.0 (2 шт * 25 = 50). Итого = 650
    client.post("/pos/cart/add", data={"product_id": "1", "tap_id": "1", "quantity": "2"})
    client.post("/pos/cart/add", data={"product_id": "10", "quantity": "1"})
    client.post("/pos/cart/add", data={"product_id": "14", "quantity": "2"})

    resp_ok = client.post(
        "/pos/checkout",
        data={
            "employee_id": "3",
            "customer_id": "1",  # взрослый покупатель (1992 г.р.), 240 баллов
            "payment_method": "Карта",
            "redeem_points": "50",
            "initial_status": "Готовится",
        },
        follow_redirects=True,
    )
    body = resp_ok.get_data(as_text=True)
    assert resp_ok.status_code == 200
    assert "успешно оформлен на сумму 600.00" in body

    last_order = db.query_one("SELECT TOP 1 * FROM [orders] ORDER BY [order_id] DESC")
    assert Decimal(last_order["total_amount"]) == Decimal("600.00")
    assert last_order["status"] == "Готовится"
    oid = last_order["order_id"]

    # Проверяем детали заказа
    items = db.query("SELECT * FROM [order_items] WHERE [order_id] = ?", (oid,))
    assert len(items) == 3

    # Проверяем списание крана и техкарт
    tap1_after = float(db.query_scalar("SELECT [remaining_volume_l] FROM [taps] WHERE [tap_id] = 1"))
    chicken_after = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 10"))
    lavash_after = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 12"))
    pet1_after = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 18"))
    bonus_after = int(db.query_scalar("SELECT [bonus_points] FROM [customers] WHERE [customer_id] = 1"))

    assert tap1_after == pytest.approx(tap1_before - 2.0, abs=1e-3)
    assert chicken_after == pytest.approx(chicken_before - 0.18, abs=1e-3)
    assert lavash_after == pytest.approx(lavash_before - 1.0, abs=1e-3)
    assert pet1_after == pytest.approx(pet1_before - 2.0, abs=1e-3)
    # 5% от 600 = 30 начислено, 50 списано
    assert bonus_after == bonus_before - 50 + 30

    # Проверяем обновление статуса заказа и карточку чека
    for st in ("Готов", "Выдан", "Отменен"):
        r_st = client.post(
            f"/orders/{oid}/status",
            data={"status": st, "next": f"/orders/{oid}"},
            follow_redirects=True,
        )
        assert r_st.status_code == 200
        assert db.query_scalar("SELECT [status] FROM [orders] WHERE [order_id] = ?", (oid,)) == st


# ----------------------------------------------------------------------
# 3. Пивные краны
# ----------------------------------------------------------------------


def test_taps_connect_keg_status_free_and_crud(client, db):
    keg_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 1"))

    # Подключаем кегу к свободному крану №5 (tap_id=5) со списанием со склада
    resp_conn = client.post(
        "/taps/5/connect",
        data={"product_id": "1", "keg_volume_l": "30", "stock_item_id": "1"},
        follow_redirects=True,
    )
    assert resp_conn.status_code == 200
    assert "подключена" in resp_conn.get_data(as_text=True)

    tap5 = db.query_one("SELECT * FROM [taps] WHERE [tap_id] = 5")
    assert tap5["product_id"] == 1
    assert tap5["keg_volume_l"] == pytest.approx(30.0)
    assert tap5["remaining_volume_l"] == pytest.approx(30.0)
    assert tap5["status"] == "Активен"
    assert tap5["connected_at"] is not None

    keg_after = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 1"))
    assert keg_after == pytest.approx(keg_before - 30.0, abs=1e-3)

    # Переводим в промывку и затем освобождаем
    client.post("/taps/5/status", data={"status": "Промывка"}, follow_redirects=True)
    assert db.query_scalar("SELECT [status] FROM [taps] WHERE [tap_id] = 5") == "Промывка"

    client.post("/taps/5/free", follow_redirects=True)
    tap5_freed = db.query_one("SELECT * FROM [taps] WHERE [tap_id] = 5")
    assert tap5_freed["product_id"] is None
    assert tap5_freed["status"] == "Свободен"

    # Создаем новый кран, проверяем уникальность номера, редактируем и удаляем
    client.post("/taps/create", data={"tap_number": "6", "status": "Свободен"}, follow_redirects=True)
    new_tap = db.query_one("SELECT * FROM [taps] WHERE [tap_number] = 6")
    assert new_tap is not None

    resp_dup = client.post(
        "/taps/create", data={"tap_number": "6", "status": "Свободен"}, follow_redirects=True
    )
    assert "уникальности" in resp_dup.get_data(as_text=True).lower()

    client.post(
        f"/taps/{new_tap['tap_id']}/edit",
        data={"tap_number": "7", "status": "Промывка", "product_id": ""},
        follow_redirects=True,
    )
    assert db.query_scalar("SELECT [tap_number] FROM [taps] WHERE [tap_id] = ?", (new_tap["tap_id"],)) == 7

    client.post(f"/taps/{new_tap['tap_id']}/delete", follow_redirects=True)
    assert db.query_one("SELECT * FROM [taps] WHERE [tap_id] = ?", (new_tap["tap_id"],)) is None


# ----------------------------------------------------------------------
# 4. Склад и техкарты
# ----------------------------------------------------------------------


def test_warehouse_stock_and_tech_cards_crud(client, db):
    # Создаем складскую позицию
    client.post(
        "/warehouse/stock/create",
        data={
            "name": "Тестовый соус барбекю",
            "item_type": "Ингредиент",
            "unit": "кг",
            "current_qty": "3.5",
            "min_qty": "1.0",
        },
        follow_redirects=True,
    )
    stock = db.query_one("SELECT * FROM [stock_items] WHERE [name] = ?", ("Тестовый соус барбекю",))
    assert stock is not None
    sid = stock["stock_item_id"]

    # Редактируем
    client.post(
        f"/warehouse/stock/{sid}/edit",
        data={
            "name": "Тестовый соус барбекю+",
            "item_type": "Ингредиент",
            "unit": "кг",
            "current_qty": "4.0",
            "min_qty": "1.5",
        },
        follow_redirects=True,
    )
    assert db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = ?", (sid,)) == pytest.approx(4.0)

    # Создаем техкарту
    client.post(
        "/warehouse/tech-cards/create",
        data={"product_id": "12", "stock_item_id": str(sid), "amount_per_unit": "0.04"},
        follow_redirects=True,
    )
    tc = db.query_one(
        "SELECT * FROM [tech_cards] WHERE [product_id] = 12 AND [stock_item_id] = ?", (sid,)
    )
    assert tc is not None

    # Попытка удалить используемую позицию склада -> перехват ошибки FK
    resp_fk = client.post(f"/warehouse/stock/{sid}/delete", follow_redirects=True)
    assert resp_fk.status_code == 200
    assert "ссылаются связанные записи" in resp_fk.get_data(as_text=True)

    # Редактируем техкарту, удаляем техкарту, затем удаляем позицию склада
    client.post(
        f"/warehouse/tech-cards/{tc['tech_card_id']}/edit",
        data={"product_id": "12", "stock_item_id": str(sid), "amount_per_unit": "0.06"},
        follow_redirects=True,
    )
    assert db.query_scalar("SELECT [amount_per_unit] FROM [tech_cards] WHERE [tech_card_id] = ?", (tc["tech_card_id"],)) == pytest.approx(0.06)

    client.post(f"/warehouse/tech-cards/{tc['tech_card_id']}/delete", follow_redirects=True)
    client.post(f"/warehouse/stock/{sid}/delete", follow_redirects=True)
    assert db.query_one("SELECT * FROM [stock_items] WHERE [stock_item_id] = ?", (sid,)) is None


# ----------------------------------------------------------------------
# 5. Поставки
# ----------------------------------------------------------------------


def test_supplies_create_and_accept(client, db):
    qty6_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 6"))
    qty7_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 7"))

    # 1) Сразу принятая поставка с двумя строками
    resp = client.post(
        "/supplies/create",
        data={
            "supplier_id": "2",
            "employee_id": "4",
            "supply_date": "2026-12-14T11:00",
            "status": "Принята",
            "stock_item_id": ["6", "7"],
            "quantity": ["2.5", "1.0"],
            "purchase_price": ["400", "900"],
            "expiration_date": ["2027-03-01", "2027-02-15"],
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "1900.00" in resp.get_data(as_text=True)

    assert float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 6")) == pytest.approx(qty6_before + 2.5)
    assert float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 7")) == pytest.approx(qty7_before + 1.0)

    # 2) Ожидаемая поставка -> склад не меняется, затем "Принять на склад" -> увеличивается
    client.post(
        "/supplies/create",
        data={
            "supplier_id": "2",
            "employee_id": "4",
            "status": "Ожидается",
            "stock_item_id": ["6"],
            "quantity": ["1.5"],
            "purchase_price": ["380"],
            "expiration_date": [""],
        },
        follow_redirects=True,
    )
    pending = db.query_one("SELECT TOP 1 * FROM [supplies] ORDER BY [supply_id] DESC")
    assert pending["status"] == "Ожидается"
    assert float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 6")) == pytest.approx(qty6_before + 2.5)

    client.post(f"/supplies/{pending['supply_id']}/accept", follow_redirects=True)
    assert db.query_scalar("SELECT [status] FROM [supplies] WHERE [supply_id] = ?", (pending["supply_id"],)) == "Принята"
    assert float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 6")) == pytest.approx(qty6_before + 4.0)


# ----------------------------------------------------------------------
# 6. Справочники: CRUD всех 5 таблиц + перехват ошибок FK и UNIQUE
# ----------------------------------------------------------------------


def test_directories_crud_and_constraints(client, db):
    # FK ошибка при удалении используемой категории
    resp_fk = client.post("/directories/categories/1/delete", follow_redirects=True)
    assert resp_fk.status_code == 200
    assert "ссылаются связанные записи" in resp_fk.get_data(as_text=True)

    # Categories CRUD
    client.post("/directories/categories/create", data={"name": "Напитки б/а", "is_alcohol": ""}, follow_redirects=True)
    cat = db.query_one("SELECT * FROM [categories] WHERE [name] = ?", ("Напитки б/а",))
    assert cat is not None and cat["is_alcohol"] is False
    cid = cat["category_id"]

    # Products CRUD
    client.post(
        "/directories/products/create",
        data={
            "category_id": str(cid),
            "name": "Лимонад Домашний",
            "product_type": "Снек",
            "unit": "шт",
            "price": "120.50",
            "abv": "",
            "is_available": "1",
        },
        follow_redirects=True,
    )
    prod = db.query_one("SELECT * FROM [products] WHERE [name] = ?", ("Лимонад Домашний",))
    assert prod is not None and Decimal(prod["price"]) == Decimal("120.50")
    client.post(
        f"/directories/products/{prod['product_id']}/edit",
        data={
            "category_id": str(cid),
            "name": "Лимонад Домашний 0.5",
            "product_type": "Снек",
            "unit": "шт",
            "price": "135",
            "abv": "",
            "is_available": "1",
        },
        follow_redirects=True,
    )
    assert db.query_scalar("SELECT [name] FROM [products] WHERE [product_id] = ?", (prod["product_id"],)) == "Лимонад Домашний 0.5"
    client.post(f"/directories/products/{prod['product_id']}/delete", follow_redirects=True)
    client.post(f"/directories/categories/{cid}/delete", follow_redirects=True)

    # Suppliers CRUD + UNIQUE INN error
    resp_dup_inn = client.post(
        "/directories/suppliers/create",
        data={"company_name": "Дубль", "inn": "7701458291", "supply_profile": "Пиво", "phone": ""},
        follow_redirects=True,
    )
    assert "уникальности" in resp_dup_inn.get_data(as_text=True).lower()

    client.post(
        "/directories/suppliers/create",
        data={"company_name": "ООО ТестПоставка", "inn": "", "supply_profile": "Тара", "phone": "+7 900 000-00-01"},
        follow_redirects=True,
    )
    sup = db.query_one("SELECT * FROM [suppliers] WHERE [company_name] = ?", ("ООО ТестПоставка",))
    assert sup is not None and sup["inn"] is None
    client.post(f"/directories/suppliers/{sup['supplier_id']}/delete", follow_redirects=True)

    # Employees CRUD
    client.post(
        "/directories/employees/create",
        data={"full_name": "Тестов Иван Иванович", "role": "Кассир", "phone": "", "hire_date": "2026-01-15", "is_active": "1"},
        follow_redirects=True,
    )
    emp = db.query_one("SELECT * FROM [employees] WHERE [full_name] = ?", ("Тестов Иван Иванович",))
    assert emp is not None
    client.post(f"/directories/employees/{emp['employee_id']}/delete", follow_redirects=True)

    # Customers CRUD + UNIQUE phone error
    resp_dup_phone = client.post(
        "/directories/customers/create",
        data={"full_name": "Дубль Телефон", "phone": "+7 (916) 111-22-33", "birth_date": "1990-01-01", "bonus_points": "0"},
        follow_redirects=True,
    )
    assert "уникальности" in resp_dup_phone.get_data(as_text=True).lower()

    client.post(
        "/directories/customers/create",
        data={"full_name": "Новиков Павел", "phone": "+7 999 123-45-67", "birth_date": "1995-05-20", "bonus_points": "15"},
        follow_redirects=True,
    )
    cust = db.query_one("SELECT * FROM [customers] WHERE [full_name] = ?", ("Новиков Павел",))
    assert cust is not None and cust["bonus_points"] == 15
    client.post(f"/directories/customers/{cust['customer_id']}/delete", follow_redirects=True)


# ----------------------------------------------------------------------
# 7. Отчеты и экспорт CSV / TXT
# ----------------------------------------------------------------------


def test_reports_and_exports(client, db):
    dec_total = Decimal(
        db.query_scalar(
            "SELECT SUM([total_amount]) FROM [orders] WHERE [status] <> 'Отменен' AND [created_at] >= #2026-12-01# AND [created_at] < #2027-01-01#"
        )
        or 0
    ).quantize(Decimal("0.01"))
    all_total = Decimal(
        db.query_scalar(
            "SELECT SUM([total_amount]) FROM [orders] WHERE [status] <> 'Отменен'"
        )
        or 0
    ).quantize(Decimal("0.01"))

    resp = client.get("/reports?date_from=2026-12-01&date_to=2026-12-31")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert f"{dec_total:.2f}" in body
    assert "Разливное пиво" in body

    resp_csv = client.get("/reports/export/csv")
    assert resp_csv.status_code == 200
    assert resp_csv.data.startswith(b"\xef\xbb\xbf")
    csv_text = resp_csv.data.decode("utf-8-sig")
    assert "Выручка по категориям" in csv_text
    assert "Разливное пиво" in csv_text

    resp_txt = client.get("/reports/export/txt")
    assert resp_txt.status_code == 200
    txt_text = resp_txt.data.decode("utf-8")
    assert "ОТЧЕТ МАГАЗИНА РАЗЛИВНОГО ПИВА И ШАУРМЫ" in txt_text
    assert f"{all_total:.2f}" in txt_text


# ----------------------------------------------------------------------
# 8. Реальный многопоточный HTTP-тест (проверка COM CoInitialize + RLock)
# ----------------------------------------------------------------------


def test_real_threaded_http_requests(app):
    server = make_server("127.0.0.1", 0, app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    paths = [
        "/",
        "/taps",
        "/warehouse",
        "/supplies",
        "/directories/products",
        "/database?query=qry_TapMonitor",
        "/database?query=qry_SalesByCategory",
        "/reports",
    ]

    def fetch(path: str) -> tuple[int, str]:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=15) as r:
            return r.status, r.read().decode("utf-8")

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(fetch, p) for p in paths * 2]
            for fut in concurrent.futures.as_completed(futures):
                status, html = fut.result()
                assert status == 200
                assert "Магазин разливного пива и шаурмы" in html
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_order_detail_no_external_api(client):
    with patch("web.project_api.requests.get") as mock_get:
        r = client.get("/orders/1")
        assert r.status_code == 200
        body = r.get_data(as_text=True)
        assert "Позиции чека №1" in body
        assert "Курс ЦБ РФ" not in body
        assert "Обновить курс ЦБ РФ" not in body
        assert "Рассчитать сумму в USD" not in body
        mock_get.assert_not_called()


def test_supplies_external_api_and_usd_conversion(client, db):
    # 1) Режим demo: /supplies и /supplies?extra=1
    with patch.object(project_api, "MODE", "demo"), patch("web.project_api.requests.get") as mock_get:
        r_demo = client.get("/supplies")
        assert r_demo.status_code == 200
        body_demo = r_demo.get_data(as_text=True)
        assert "Учебный пример" in body_demo
        assert "1 USD = 95.00 ₽" in body_demo
        assert 'name="purchase_price_usd"' in body_demo
        assert "≈" in body_demo and "$" in body_demo

        r_demo_extra = client.get("/supplies?extra=1")
        assert r_demo_extra.status_code == 200
        assert "1 USD = 95.00 ₽" in r_demo_extra.get_data(as_text=True)
        mock_get.assert_not_called()

    # 2) Режим offline
    with patch.object(project_api, "MODE", "offline"), patch("web.project_api.requests.get") as mock_get:
        r_off = client.get("/supplies?extra=1")
        assert r_off.status_code == 200
        body_off = r_off.get_data(as_text=True)
        assert 'role="alert"' in body_off
        assert "Время ожидания истекло" in body_off
        mock_get.assert_not_called()

    # 3) Режим live (мок HTTP)
    with patch.object(project_api, "MODE", "live"), patch("web.project_api.requests.get") as mock_get:
        mock_get.return_value.json.return_value = {
            "Date": "2026-12-15T11:30:00+03:00",
            "Valute": {"USD": {"Value": 90.0}},
        }
        r_live = client.get("/supplies?extra=1")
        assert r_live.status_code == 200
        body_live = r_live.get_data(as_text=True)
        assert "Учебный пример" not in body_live
        assert "1 USD = 90.00 ₽" in body_live
        assert "ЦБ РФ (cbr-xml-daily.ru)" in body_live

    # 4) Серверный фолбэк: отправка цены только в USD (purchase_price пусто)
    qty6_before = float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 6"))
    with patch.object(project_api, "MODE", "demo"):
        r_usd_post = client.post(
            "/supplies/create",
            data={
                "supplier_id": "2",
                "employee_id": "4",
                "status": "Принята",
                "stock_item_id": ["6"],
                "quantity": ["2"],
                "purchase_price": [""],
                "purchase_price_usd": ["10.00"],
                "expiration_date": [""],
            },
            follow_redirects=True,
        )
        assert r_usd_post.status_code == 200
        # 10.00 USD * 95.00 = 950.00 ₽ за ед., 2 * 950.00 = 1900.00 ₽
        assert "1900.00" in r_usd_post.get_data(as_text=True)

    last_sup = db.query_one("SELECT TOP 1 * FROM [supplies] ORDER BY [supply_id] DESC")
    assert Decimal(last_sup["total_cost"]) == Decimal("1900.00")
    assert float(db.query_scalar("SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = 6")) == pytest.approx(qty6_before + 2.0)


# ----------------------------------------------------------------------
# 9. Контроль неприкосновенности основной БД
# ----------------------------------------------------------------------


def test_main_database_untouched(main_db_initial_sha256: str):
    assert _file_sha256(MAIN_DB_PATH) == main_db_initial_sha256
