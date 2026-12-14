"""Слой бизнес-логики и транзакционных операций для BeerShop.accdb."""

from __future__ import annotations

import csv
import datetime
import decimal
import io
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any

from web.db import AccessDb

ORDER_STATUSES = ("Готовится", "Готов", "Выдан", "Отменен")
PAYMENT_METHODS = ("Карта", "СБП", "Наличные")
TAP_STATUSES = ("Активен", "Свободен", "Промывка", "Пуст")
STOCK_ITEM_TYPES = ("Кега", "Снек", "Ингредиент", "Тара")
PRODUCT_TYPES = ("Разливное пиво", "Снек", "Шаурма", "Тара")
SUPPLY_STATUSES = ("Принята", "Ожидается", "Отменена")
EMPLOYEE_ROLES = ("Кассир", "Наливщик", "Шаурмист", "Администратор")

DB_TABLES: list[dict[str, str]] = [
    {"name": "suppliers", "title": "Поставщики", "pk": "supplier_id"},
    {"name": "supplies", "title": "Поставки (накладные)", "pk": "supply_id"},
    {"name": "supply_items", "title": "Позиции поставок", "pk": "supply_item_id"},
    {"name": "stock_items", "title": "Складские позиции", "pk": "stock_item_id"},
    {"name": "categories", "title": "Категории товаров", "pk": "category_id"},
    {"name": "products", "title": "Товары (меню)", "pk": "product_id"},
    {"name": "tech_cards", "title": "Технологические карты", "pk": "tech_card_id"},
    {"name": "taps", "title": "Пивные краны", "pk": "tap_id"},
    {"name": "employees", "title": "Сотрудники", "pk": "employee_id"},
    {"name": "customers", "title": "Покупатели", "pk": "customer_id"},
    {"name": "orders", "title": "Заказы (чеки)", "pk": "order_id"},
    {"name": "order_items", "title": "Позиции заказов", "pk": "order_item_id"},
]
DB_TABLES_MAP = {t["name"]: t for t in DB_TABLES}

SAVED_QUERIES: list[dict[str, str]] = [
    {
        "name": "qry_TapMonitor",
        "title": "Мониторинг пивных кранов",
        "description": "Текущее состояние всех кранов, подключённых сортов, остатков кег в литрах и процентах.",
    },
    {
        "name": "qry_LowStock",
        "title": "Дефицит на складе",
        "description": "Позиции склада, где текущий остаток меньше или равен минимальному порогу.",
    },
    {
        "name": "qry_MenuWithTechCards",
        "title": "Меню и техкарты",
        "description": "Позиции меню с привязанными ингредиентами техкарт и их остатками на складе.",
    },
    {
        "name": "qry_OrderHistory",
        "title": "История чеков",
        "description": "Заказы с именами кассиров, покупателей, суммой, способом оплаты и статусом.",
    },
    {
        "name": "qry_OrderDetails",
        "title": "Детализация позиций чеков",
        "description": "Подробная расшифровка строк заказов с товарами, кранами и стоимостью позиций.",
    },
    {
        "name": "qry_SuppliesHistory",
        "title": "Журнал поставок",
        "description": "Поставки с поставщиками, приёмщиками и детальными товарными строками.",
    },
    {
        "name": "qry_SalesByCategory",
        "title": "Продажи по категориям",
        "description": "Агрегированное количество и выручка в разрезе категорий товаров.",
    },
]
SAVED_QUERIES_MAP = {q["name"]: q for q in SAVED_QUERIES}


class ServiceValidationError(ValueError):
    """Ошибка валидации входных данных или бизнес-правила."""


def clean_str(
    val: Any, field_name: str, required: bool = False, max_len: int | None = None
) -> str | None:
    text = ("" if val is None else str(val)).strip()
    if not text:
        if required:
            raise ServiceValidationError(f"Поле «{field_name}» обязательно для заполнения.")
        return None
    if max_len is not None and len(text) > max_len:
        raise ServiceValidationError(
            f"Поле «{field_name}» не должно превышать {max_len} символов."
        )
    return text


def parse_int(
    val: Any,
    field_name: str,
    min_val: int | None = None,
    max_val: int | None = None,
    required: bool = True,
) -> int | None:
    raw = ("" if val is None else str(val)).strip()
    if not raw:
        if required:
            raise ServiceValidationError(f"Укажите целое число для поля «{field_name}».")
        return None
    try:
        num = int(raw)
    except ValueError as exc:
        raise ServiceValidationError(
            f"Поле «{field_name}» должно быть целым числом."
        ) from exc
    if min_val is not None and num < min_val:
        raise ServiceValidationError(
            f"Поле «{field_name}» должно быть не меньше {min_val}."
        )
    if max_val is not None and num > max_val:
        raise ServiceValidationError(
            f"Поле «{field_name}» должно быть не больше {max_val}."
        )
    return num


def parse_float(
    val: Any,
    field_name: str,
    min_val: float | None = None,
    exclusive_min: bool = False,
    required: bool = True,
) -> float | None:
    raw = ("" if val is None else str(val)).strip().replace(",", ".")
    if not raw:
        if required:
            raise ServiceValidationError(f"Укажите число для поля «{field_name}».")
        return None
    try:
        num = float(raw)
    except ValueError as exc:
        raise ServiceValidationError(f"Поле «{field_name}» должно быть числом.") from exc
    if min_val is not None:
        if exclusive_min and num <= min_val:
            raise ServiceValidationError(
                f"Поле «{field_name}» должно быть больше {min_val}."
            )
        if not exclusive_min and num < min_val:
            raise ServiceValidationError(
                f"Поле «{field_name}» должно быть не меньше {min_val}."
            )
    return num


def parse_decimal(
    val: Any,
    field_name: str,
    min_val: Decimal | None = None,
    required: bool = True,
) -> Decimal | None:
    raw = ("" if val is None else str(val)).strip().replace(",", ".")
    if not raw:
        if required:
            raise ServiceValidationError(f"Укажите сумму для поля «{field_name}».")
        return None
    try:
        num = Decimal(raw).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ServiceValidationError(f"Поле «{field_name}» должно быть числом.") from exc
    if min_val is not None and num < min_val:
        raise ServiceValidationError(
            f"Поле «{field_name}» должно быть не меньше {min_val}."
        )
    return num


def parse_date(
    val: Any, field_name: str, required: bool = False
) -> datetime.date | None:
    raw = ("" if val is None else str(val)).strip()
    if not raw:
        if required:
            raise ServiceValidationError(f"Укажите дату для поля «{field_name}».")
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ServiceValidationError(
        f"Неверный формат даты в поле «{field_name}» (ожидается ГГГГ-ММ-ДД или ДД.ММ.ГГГГ)."
    )


def parse_datetime(
    val: Any, field_name: str, required: bool = False
) -> datetime.datetime | None:
    raw = ("" if val is None else str(val)).strip()
    if not raw:
        if required:
            raise ServiceValidationError(f"Укажите дату и время для поля «{field_name}».")
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(raw, fmt)
        except ValueError:
            continue
    raise ServiceValidationError(
        f"Неверный формат даты и времени в поле «{field_name}»."
    )


def calculate_age(
    birth_date: datetime.date | datetime.datetime,
    today: datetime.date | None = None,
) -> int:
    ref = today or datetime.date.today()
    bd = birth_date.date() if isinstance(birth_date, datetime.datetime) else birth_date
    return ref.year - bd.year - ((ref.month, ref.day) < (bd.month, bd.day))


# ---------------------------------------------------------------------------
# Касса и заказы (POS + Orders)
# ---------------------------------------------------------------------------


def get_pos_context(
    db: AccessDb,
    category_id: int | None = None,
    search: str = "",
    order_status: str = "Все",
) -> dict[str, Any]:
    with db.connect() as s:
        categories = s.query(
            "SELECT [category_id], [name], [is_alcohol] FROM [categories] ORDER BY [category_id]"
        )
        products = s.query(
            """
            SELECT p.[product_id], p.[category_id], c.[name] AS category_name,
                   c.[is_alcohol], p.[name], p.[product_type], p.[unit],
                   p.[price], p.[abv], p.[is_available]
            FROM [products] AS p
            INNER JOIN [categories] AS c ON p.[category_id] = c.[category_id]
            ORDER BY c.[category_id], p.[name]
            """
        )
        active_taps = s.query(
            """
            SELECT [tap_id], [tap_number], [product_id], [keg_volume_l],
                   [remaining_volume_l], [status]
            FROM [taps]
            WHERE [status] = 'Активен' AND [product_id] IS NOT NULL
            ORDER BY [tap_number]
            """
        )
        employees = s.query(
            """
            SELECT [employee_id], [full_name], [role], [is_active]
            FROM [employees]
            WHERE [is_active] = True
            ORDER BY [full_name]
            """
        )
        customers = s.query(
            """
            SELECT [customer_id], [full_name], [phone], [birth_date], [bonus_points]
            FROM [customers]
            ORDER BY [full_name]
            """
        )
        orders = _fetch_orders(s, status_filter=order_status, limit=30)

    taps_by_product: dict[int, list[dict[str, Any]]] = {}
    for tap in active_taps:
        pid = tap["product_id"]
        if pid is not None:
            taps_by_product.setdefault(int(pid), []).append(tap)

    search_low = search.strip().lower()
    filtered_products: list[dict[str, Any]] = []
    for p in products:
        if category_id is not None and int(p["category_id"]) != category_id:
            continue
        if search_low and search_low not in str(p["name"]).lower():
            continue
        p["taps"] = taps_by_product.get(int(p["product_id"]), [])
        filtered_products.append(p)

    today = datetime.date.today()
    for c in customers:
        bd = c.get("birth_date")
        c["age"] = calculate_age(bd, today) if bd else None

    return {
        "categories": categories,
        "products": filtered_products,
        "employees": employees,
        "customers": customers,
        "orders": orders,
        "order_statuses": ORDER_STATUSES,
        "payment_methods": PAYMENT_METHODS,
    }


def validate_add_to_cart(
    db: AccessDb,
    cart: list[dict[str, Any]],
    product_id: int,
    quantity: float,
    tap_id: int | None = None,
) -> list[dict[str, Any]]:
    if quantity <= 0:
        raise ServiceValidationError("Количество должно быть больше нуля.")

    with db.connect() as s:
        product = s.query_one(
            """
            SELECT p.[product_id], p.[name], p.[product_type], p.[unit],
                   p.[price], p.[is_available], c.[is_alcohol], c.[name] AS category_name
            FROM [products] AS p
            INNER JOIN [categories] AS c ON p.[category_id] = c.[category_id]
            WHERE p.[product_id] = ?
            """,
            (product_id,),
        )
        if not product:
            raise ServiceValidationError("Выбранный товар не найден.")
        if not product["is_available"]:
            raise ServiceValidationError(
                f"Товар «{product['name']}» сейчас недоступен к продаже."
            )

        is_tap_product = bool(product["is_alcohol"]) or product["product_type"] == "Разливное пиво"
        tap_number = None
        if is_tap_product:
            if tap_id is None:
                raise ServiceValidationError(
                    f"Для разливного пива «{product['name']}» выберите активный кран."
                )
            tap = s.query_one(
                """
                SELECT [tap_id], [tap_number], [product_id], [remaining_volume_l], [status]
                FROM [taps]
                WHERE [tap_id] = ?
                """,
                (tap_id,),
            )
            if not tap:
                raise ServiceValidationError("Указанный кран не найден.")
            if tap["status"] != "Активен" or tap["product_id"] != product_id:
                raise ServiceValidationError(
                    f"Кран №{tap['tap_number']} не активен для сорта «{product['name']}»."
                )
            already_tap_qty = sum(
                float(item["quantity"])
                for item in cart
                if item.get("tap_id") == tap_id
            )
            rem = float(tap["remaining_volume_l"] or 0.0)
            if already_tap_qty + quantity > rem + 1e-6:
                raise ServiceValidationError(
                    f"На кране №{tap['tap_number']} недостаточно пива: осталось {rem:.2f} л (в корзине уже {already_tap_qty:.2f} л)."
                )
            tap_number = int(tap["tap_number"])
        else:
            tap_id = None

        # Предварительная проверка остатков по техкарте
        tc_rows = s.query(
            """
            SELECT tc.[stock_item_id], tc.[amount_per_unit], s.[name], s.[current_qty], s.[unit]
            FROM [tech_cards] AS tc
            INNER JOIN [stock_items] AS s ON tc.[stock_item_id] = s.[stock_item_id]
            WHERE tc.[product_id] = ?
            """,
            (product_id,),
        )
        if tc_rows:
            existing_prod_qty = sum(
                float(item["quantity"])
                for item in cart
                if int(item["product_id"]) == product_id
            )
            total_prod_qty = existing_prod_qty + quantity
            for tc in tc_rows:
                needed = float(tc["amount_per_unit"]) * total_prod_qty
                avail = float(tc["current_qty"])
                if needed > avail + 1e-6:
                    raise ServiceValidationError(
                        f"Недостаточно ингредиента «{tc['name']}» на складе для «{product['name']}»: нужно {needed:.2f} {tc['unit']}, доступно {avail:.2f} {tc['unit']}."
                    )

    new_cart = [dict(item) for item in cart]
    for item in new_cart:
        if int(item["product_id"]) == product_id and item.get("tap_id") == tap_id:
            item["quantity"] = round(float(item["quantity"]) + quantity, 3)
            return new_cart

    new_cart.append(
        {
            "product_id": int(product["product_id"]),
            "name": str(product["name"]),
            "category_name": str(product["category_name"]),
            "unit": str(product["unit"]),
            "price": str(Decimal(product["price"]).quantize(Decimal("0.01"))),
            "is_alcohol": bool(product["is_alcohol"]),
            "tap_id": tap_id,
            "tap_number": tap_number,
            "quantity": round(float(quantity), 3),
        }
    )
    return new_cart


def enrich_cart(cart: list[dict[str, Any]]) -> dict[str, Any]:
    items = []
    subtotal = Decimal("0.00")
    has_alcohol = False
    for idx, raw in enumerate(cart):
        price = Decimal(str(raw["price"])).quantize(Decimal("0.01"))
        qty = float(raw["quantity"])
        line_total = (Decimal(str(qty)) * price).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        subtotal += line_total
        if raw.get("is_alcohol"):
            has_alcohol = True
        items.append(
            {
                **raw,
                "index": idx,
                "price_dec": price,
                "line_total": line_total,
            }
        )
    return {
        "items": items,
        "subtotal": subtotal.quantize(Decimal("0.01")),
        "has_alcohol": has_alcohol,
    }


def checkout_order(
    db: AccessDb,
    cart: list[dict[str, Any]],
    employee_id: int,
    customer_id: int | None = None,
    payment_method: str = "Карта",
    confirm_18: bool = False,
    redeem_points: int = 0,
    initial_status: str = "Готовится",
) -> dict[str, Any]:
    if not cart:
        raise ServiceValidationError("Корзина пуста. Добавьте хотя бы один товар.")
    if payment_method not in PAYMENT_METHODS:
        raise ServiceValidationError("Указан недопустимый способ оплаты.")
    if initial_status not in ORDER_STATUSES:
        raise ServiceValidationError("Указан недопустимый статус заказа.")
    if redeem_points < 0:
        raise ServiceValidationError("Количество списываемых бонусов не может быть отрицательным.")

    with db.transaction() as s:
        employee = s.query_one(
            "SELECT [employee_id], [full_name], [is_active] FROM [employees] WHERE [employee_id] = ?",
            (employee_id,),
        )
        if not employee:
            raise ServiceValidationError("Выбранный кассир не найден.")

        resolved_lines: list[dict[str, Any]] = []
        has_alcohol = False
        subtotal = Decimal("0.00")
        tap_needed: dict[int, float] = {}
        stock_needed: dict[int, float] = {}
        stock_meta: dict[int, dict[str, Any]] = {}

        for raw in cart:
            pid = int(raw["product_id"])
            qty = float(raw["quantity"])
            tap_id = int(raw["tap_id"]) if raw.get("tap_id") is not None else None
            if qty <= 0:
                raise ServiceValidationError("Количество товара в чеке должно быть больше нуля.")

            product = s.query_one(
                """
                SELECT p.[product_id], p.[name], p.[product_type], p.[price], p.[is_available],
                       c.[is_alcohol]
                FROM [products] AS p
                INNER JOIN [categories] AS c ON p.[category_id] = c.[category_id]
                WHERE p.[product_id] = ?
                """,
                (pid,),
            )
            if not product:
                raise ServiceValidationError(f"Товар ID={pid} не найден в базе данных.")
            if not product["is_available"]:
                raise ServiceValidationError(
                    f"Товар «{product['name']}» снят с продажи."
                )

            is_alc = bool(product["is_alcohol"])
            if is_alc:
                has_alcohol = True

            is_tap_product = is_alc or product["product_type"] == "Разливное пиво"
            if is_tap_product:
                if tap_id is None:
                    raise ServiceValidationError(
                        f"Для пива «{product['name']}» не выбран кран."
                    )
                tap_needed[tap_id] = tap_needed.get(tap_id, 0.0) + qty

            price = Decimal(product["price"]).quantize(Decimal("0.01"))
            line_sum = (Decimal(str(qty)) * price).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            subtotal += line_sum

            resolved_lines.append(
                {
                    "product_id": pid,
                    "product_name": product["name"],
                    "tap_id": tap_id,
                    "quantity": qty,
                    "price_at_sale": price,
                }
            )

            tc_rows = s.query(
                """
                SELECT tc.[stock_item_id], tc.[amount_per_unit], s.[name], s.[current_qty], s.[unit]
                FROM [tech_cards] AS tc
                INNER JOIN [stock_items] AS s ON tc.[stock_item_id] = s.[stock_item_id]
                WHERE tc.[product_id] = ?
                """,
                (pid,),
            )
            for tc in tc_rows:
                sid = int(tc["stock_item_id"])
                stock_needed[sid] = stock_needed.get(sid, 0.0) + float(tc["amount_per_unit"]) * qty
                stock_meta[sid] = {
                    "name": tc["name"],
                    "current_qty": float(tc["current_qty"]),
                    "unit": tc["unit"],
                }

        # Проверка 18+ и бонусного счёта
        customer_bonus = 0
        if customer_id is not None:
            customer = s.query_one(
                """
                SELECT [customer_id], [full_name], [birth_date], [bonus_points]
                FROM [customers]
                WHERE [customer_id] = ?
                """,
                (customer_id,),
            )
            if not customer:
                raise ServiceValidationError("Выбранный покупатель не найден.")
            customer_bonus = int(customer["bonus_points"] or 0)
            if has_alcohol:
                bd = customer["birth_date"]
                if bd is None:
                    if not confirm_18:
                        raise ServiceValidationError(
                            f"У покупателя {customer['full_name']} не указана дата рождения. Подтвердите возраст 18+."
                        )
                else:
                    age = calculate_age(bd)
                    if age < 18:
                        raise ServiceValidationError(
                            f"Продажа алкоголя запрещена: покупателю {customer['full_name']} менее 18 лет (возраст: {age})."
                        )
            if redeem_points > customer_bonus:
                raise ServiceValidationError(
                    f"Недостаточно бонусов: доступно {customer_bonus}, запрошено {redeem_points}."
                )
        else:
            if redeem_points > 0:
                raise ServiceValidationError(
                    "Списание бонусов невозможно для анонимного покупателя."
                )
            if has_alcohol and not confirm_18:
                raise ServiceValidationError(
                    "Для продажи алкогольной продукции подтвердите возраст покупателя (18+)."
                )

        if Decimal(redeem_points) > subtotal:
            raise ServiceValidationError(
                f"Нельзя списать больше бонусов ({redeem_points}), чем сумма заказа ({subtotal} ₽)."
            )

        # Проверка остатков на кранах
        tap_current: dict[int, float] = {}
        for tid, needed_l in tap_needed.items():
            tap = s.query_one(
                """
                SELECT [tap_id], [tap_number], [product_id], [remaining_volume_l], [status]
                FROM [taps]
                WHERE [tap_id] = ?
                """,
                (tid,),
            )
            if not tap or tap["status"] != "Активен":
                num = tap["tap_number"] if tap else tid
                raise ServiceValidationError(f"Кран №{num} не активен для розлива.")
            for line in resolved_lines:
                if line["tap_id"] == tid and tap["product_id"] != line["product_id"]:
                    raise ServiceValidationError(
                        f"Кран №{tap['tap_number']} подключён к другому сорту пива."
                    )
            rem = float(tap["remaining_volume_l"] or 0.0)
            if needed_l > rem + 1e-6:
                raise ServiceValidationError(
                    f"На кране №{tap['tap_number']} недостаточно пива (осталось {rem:.2f} л, нужно {needed_l:.2f} л)."
                )
            tap_current[tid] = rem

        # Проверка остатков на складе по техкартам
        for sid, needed_qty in stock_needed.items():
            meta = stock_meta[sid]
            if needed_qty > meta["current_qty"] + 1e-6:
                raise ServiceValidationError(
                    f"Недостаточно на складе «{meta['name']}»: нужно {needed_qty:.3f} {meta['unit']}, в наличии {meta['current_qty']:.3f} {meta['unit']}."
                )

        final_total = (subtotal - Decimal(redeem_points)).quantize(Decimal("0.01"))
        accrued_points = int(
            (final_total * Decimal("0.05")).to_integral_value(rounding=ROUND_FLOOR)
        )
        now = datetime.datetime.now().replace(microsecond=0)

        order_id = s.execute_insert(
            """
            INSERT INTO [orders]
                ([employee_id], [customer_id], [created_at], [total_amount], [payment_method], [status])
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (employee_id, customer_id, now, final_total, payment_method, initial_status),
        )

        for line in resolved_lines:
            s.execute(
                """
                INSERT INTO [order_items]
                    ([order_id], [product_id], [tap_id], [quantity], [price_at_sale])
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    line["product_id"],
                    line["tap_id"],
                    line["quantity"],
                    line["price_at_sale"],
                ),
            )

        for tid, needed_l in tap_needed.items():
            new_rem = round(max(0.0, tap_current[tid] - needed_l), 3)
            new_status = "Активен"
            if new_rem <= 0.001:
                new_rem = 0.0
                new_status = "Пуст"
            s.execute(
                "UPDATE [taps] SET [remaining_volume_l] = ?, [status] = ? WHERE [tap_id] = ?",
                (new_rem, new_status, tid),
            )

        for sid, needed_qty in stock_needed.items():
            new_qty = round(max(0.0, stock_meta[sid]["current_qty"] - needed_qty), 3)
            s.execute(
                "UPDATE [stock_items] SET [current_qty] = ? WHERE [stock_item_id] = ?",
                (new_qty, sid),
            )

        if customer_id is not None:
            new_bonus = customer_bonus - redeem_points + accrued_points
            s.execute(
                "UPDATE [customers] SET [bonus_points] = ? WHERE [customer_id] = ?",
                (new_bonus, customer_id),
            )

    return {
        "order_id": order_id,
        "subtotal": subtotal,
        "redeemed_points": redeem_points,
        "accrued_points": accrued_points if customer_id is not None else 0,
        "total_amount": final_total,
    }


def _fetch_orders(
    s: Any, status_filter: str = "Все", limit: int | None = None
) -> list[dict[str, Any]]:
    top_clause = f"TOP {int(limit)} " if limit else ""
    base_sql = f"""
        SELECT {top_clause}o.[order_id], o.[created_at], o.[employee_id],
               e.[full_name] AS employee_name, o.[customer_id],
               cu.[full_name] AS customer_name, o.[total_amount],
               o.[payment_method], o.[status]
        FROM ([orders] AS o
        INNER JOIN [employees] AS e ON o.[employee_id] = e.[employee_id])
        LEFT JOIN [customers] AS cu ON o.[customer_id] = cu.[customer_id]
    """
    if status_filter and status_filter != "Все":
        sql = base_sql + " WHERE o.[status] = ? ORDER BY o.[created_at] DESC, o.[order_id] DESC"
        return s.query(sql, (status_filter,))
    sql = base_sql + " ORDER BY o.[created_at] DESC, o.[order_id] DESC"
    return s.query(sql)


def list_orders(
    db: AccessDb, status_filter: str = "Все", limit: int | None = None
) -> list[dict[str, Any]]:
    with db.connect() as s:
        return _fetch_orders(s, status_filter=status_filter, limit=limit)


def get_order_detail(
    db: AccessDb, order_id: int
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    with db.connect() as s:
        order = s.query_one(
            """
            SELECT o.[order_id], o.[created_at], o.[employee_id],
                   e.[full_name] AS employee_name, e.[role] AS employee_role,
                   o.[customer_id], cu.[full_name] AS customer_name,
                   cu.[phone] AS customer_phone, o.[total_amount],
                   o.[payment_method], o.[status]
            FROM ([orders] AS o
            INNER JOIN [employees] AS e ON o.[employee_id] = e.[employee_id])
            LEFT JOIN [customers] AS cu ON o.[customer_id] = cu.[customer_id]
            WHERE o.[order_id] = ?
            """,
            (order_id,),
        )
        if not order:
            return None, []
        items = s.query(
            """
            SELECT oi.[order_item_id], oi.[product_id], p.[name] AS product_name,
                   c.[name] AS category_name, oi.[tap_id], t.[tap_number],
                   oi.[quantity], p.[unit], oi.[price_at_sale],
                   CCur(oi.[quantity] * oi.[price_at_sale]) AS line_total
            FROM ((order_items AS oi
            INNER JOIN products AS p ON oi.[product_id] = p.[product_id])
            INNER JOIN categories AS c ON p.[category_id] = c.[category_id])
            LEFT JOIN taps AS t ON oi.[tap_id] = t.[tap_id]
            WHERE oi.[order_id] = ?
            ORDER BY oi.[order_item_id]
            """,
            (order_id,),
        )
        return order, items


def update_order_status(db: AccessDb, order_id: int, new_status: str) -> None:
    if new_status not in ORDER_STATUSES:
        raise ServiceValidationError(f"Недопустимый статус заказа: {new_status}")
    with db.connect() as s:
        existing = s.query_one(
            "SELECT [order_id] FROM [orders] WHERE [order_id] = ?", (order_id,)
        )
        if not existing:
            raise ServiceValidationError(f"Заказ №{order_id} не найден.")
        s.execute(
            "UPDATE [orders] SET [status] = ? WHERE [order_id] = ?",
            (new_status, order_id),
        )


# ---------------------------------------------------------------------------
# Пивные краны (Taps)
# ---------------------------------------------------------------------------


def list_taps(db: AccessDb) -> list[dict[str, Any]]:
    rows = db.query(
        """
        SELECT t.[tap_id], t.[tap_number], t.[product_id], p.[name] AS product_name,
               p.[abv], p.[price] AS price_per_l, t.[keg_volume_l],
               t.[remaining_volume_l], t.[connected_at], t.[status]
        FROM [taps] AS t
        LEFT JOIN [products] AS p ON t.[product_id] = p.[product_id]
        ORDER BY t.[tap_number]
        """
    )
    for row in rows:
        keg_vol = float(row["keg_volume_l"] or 0.0)
        rem_vol = float(row["remaining_volume_l"] or 0.0)
        row["remaining_pct"] = round((rem_vol * 100.0) / keg_vol, 1) if keg_vol > 0 else 0.0
    return rows


def list_beer_products(db: AccessDb) -> list[dict[str, Any]]:
    return db.query(
        """
        SELECT p.[product_id], p.[name], p.[abv], p.[price], p.[is_available]
        FROM [products] AS p
        INNER JOIN [categories] AS c ON p.[category_id] = c.[category_id]
        WHERE c.[is_alcohol] = True OR p.[product_type] = 'Разливное пиво'
        ORDER BY p.[name]
        """
    )


def list_keg_stock_items(db: AccessDb) -> list[dict[str, Any]]:
    return db.query(
        """
        SELECT [stock_item_id], [name], [unit], [current_qty]
        FROM [stock_items]
        WHERE [item_type] = 'Кега'
        ORDER BY [name]
        """
    )


def connect_keg_to_tap(
    db: AccessDb,
    tap_id: int,
    product_id: int,
    keg_volume_l: float,
    stock_item_id: int | None = None,
) -> None:
    if keg_volume_l <= 0:
        raise ServiceValidationError("Объём кеги должен быть больше нуля.")

    now = datetime.datetime.now().replace(microsecond=0)
    with db.transaction() as s:
        tap = s.query_one("SELECT [tap_id] FROM [taps] WHERE [tap_id] = ?", (tap_id,))
        if not tap:
            raise ServiceValidationError("Кран не найден.")
        product = s.query_one(
            "SELECT [product_id], [name] FROM [products] WHERE [product_id] = ?",
            (product_id,),
        )
        if not product:
            raise ServiceValidationError("Выбранный сорт пива не найден.")

        if stock_item_id is not None:
            stock = s.query_one(
                "SELECT [stock_item_id], [name], [unit], [current_qty] FROM [stock_items] WHERE [stock_item_id] = ?",
                (stock_item_id,),
            )
            if not stock:
                raise ServiceValidationError("Выбранная кега на складе не найдена.")
            deduct = keg_volume_l if stock["unit"] == "л" else 1.0
            avail = float(stock["current_qty"])
            if avail + 1e-6 < deduct:
                raise ServiceValidationError(
                    f"Недостаточно на складе «{stock['name']}» (доступно {avail:.2f} {stock['unit']}, требуется {deduct:.2f} {stock['unit']})."
                )
            s.execute(
                "UPDATE [stock_items] SET [current_qty] = ? WHERE [stock_item_id] = ?",
                (round(max(0.0, avail - deduct), 3), stock_item_id),
            )

        s.execute(
            """
            UPDATE [taps]
            SET [product_id] = ?, [keg_volume_l] = ?, [remaining_volume_l] = ?,
                [connected_at] = ?, [status] = ?
            WHERE [tap_id] = ?
            """,
            (product_id, keg_volume_l, keg_volume_l, now, "Активен", tap_id),
        )


def free_tap(db: AccessDb, tap_id: int) -> None:
    with db.connect() as s:
        tap = s.query_one("SELECT [tap_id] FROM [taps] WHERE [tap_id] = ?", (tap_id,))
        if not tap:
            raise ServiceValidationError("Кран не найден.")
        s.execute(
            """
            UPDATE [taps]
            SET [product_id] = ?, [keg_volume_l] = ?, [remaining_volume_l] = ?,
                [connected_at] = ?, [status] = ?
            WHERE [tap_id] = ?
            """,
            (None, None, None, None, "Свободен", tap_id),
        )


def set_tap_status(db: AccessDb, tap_id: int, status: str) -> None:
    if status not in TAP_STATUSES:
        raise ServiceValidationError(f"Недопустимый статус крана: {status}")
    if status == "Свободен":
        free_tap(db, tap_id)
        return
    with db.connect() as s:
        tap = s.query_one(
            "SELECT [tap_id], [product_id], [remaining_volume_l] FROM [taps] WHERE [tap_id] = ?",
            (tap_id,),
        )
        if not tap:
            raise ServiceValidationError("Кран не найден.")
        if status == "Активен":
            if tap["product_id"] is None:
                raise ServiceValidationError(
                    "Нельзя активировать пустой кран без подключённой кеги."
                )
            if float(tap["remaining_volume_l"] or 0.0) <= 0:
                raise ServiceValidationError(
                    "Нельзя активировать кран с нулевым остатком пива."
                )
        s.execute("UPDATE [taps] SET [status] = ? WHERE [tap_id] = ?", (status, tap_id))


def create_tap(
    db: AccessDb,
    tap_number: int,
    product_id: int | None = None,
    keg_volume_l: float | None = None,
    status: str = "Свободен",
) -> int:
    if tap_number <= 0:
        raise ServiceValidationError("Номер крана должен быть положительным.")
    if status not in TAP_STATUSES:
        raise ServiceValidationError("Недопустимый статус крана.")
    connected_at = None
    remaining = None
    if product_id is not None:
        if keg_volume_l is None or keg_volume_l <= 0:
            raise ServiceValidationError(
                "При подключении пива укажите объём кеги больше нуля."
            )
        remaining = keg_volume_l
        connected_at = datetime.datetime.now().replace(microsecond=0)
        if status == "Свободен":
            status = "Активен"
    else:
        keg_volume_l = None
        if status == "Активен":
            raise ServiceValidationError("Нельзя создать активный кран без пива.")

    return db.execute_insert(
        """
        INSERT INTO [taps]
            ([tap_number], [product_id], [keg_volume_l], [remaining_volume_l], [connected_at], [status])
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (tap_number, product_id, keg_volume_l, remaining, connected_at, status),
    )


def update_tap(
    db: AccessDb,
    tap_id: int,
    tap_number: int,
    product_id: int | None,
    keg_volume_l: float | None,
    remaining_volume_l: float | None,
    status: str,
) -> None:
    if tap_number <= 0:
        raise ServiceValidationError("Номер крана должен быть положительным.")
    if status not in TAP_STATUSES:
        raise ServiceValidationError("Недопустимый статус крана.")
    with db.connect() as s:
        existing = s.query_one(
            "SELECT [tap_id], [connected_at] FROM [taps] WHERE [tap_id] = ?",
            (tap_id,),
        )
        if not existing:
            raise ServiceValidationError("Кран не найден.")
        if product_id is None or status == "Свободен":
            if product_id is None and status == "Активен":
                raise ServiceValidationError(
                    "Нельзя сделать активным кран без подключенного сорта пива."
                )
            s.execute(
                """
                UPDATE [taps]
                SET [tap_number] = ?, [product_id] = ?, [keg_volume_l] = ?,
                    [remaining_volume_l] = ?, [connected_at] = ?, [status] = ?
                WHERE [tap_id] = ?
                """,
                (tap_number, None, None, None, None, status if product_id is None else "Свободен", tap_id),
            )
            return

        if keg_volume_l is None or keg_volume_l <= 0:
            raise ServiceValidationError("Укажите объём кеги больше нуля.")
        if remaining_volume_l is None or remaining_volume_l < 0:
            raise ServiceValidationError("Остаток пива не может быть отрицательным.")
        if remaining_volume_l > keg_volume_l + 1e-6:
            raise ServiceValidationError("Остаток пива не может превышать объём кеги.")
        conn_at = existing["connected_at"] or datetime.datetime.now().replace(microsecond=0)
        s.execute(
            """
            UPDATE [taps]
            SET [tap_number] = ?, [product_id] = ?, [keg_volume_l] = ?,
                [remaining_volume_l] = ?, [connected_at] = ?, [status] = ?
            WHERE [tap_id] = ?
            """,
            (tap_number, product_id, keg_volume_l, remaining_volume_l, conn_at, status, tap_id),
        )


def delete_tap(db: AccessDb, tap_id: int) -> None:
    db.execute("DELETE FROM [taps] WHERE [tap_id] = ?", (tap_id,))


# ---------------------------------------------------------------------------
# Склад и техкарты (Warehouse & Tech Cards)
# ---------------------------------------------------------------------------


def list_stock_items(
    db: AccessDb, low_only: bool = False, search: str = ""
) -> list[dict[str, Any]]:
    rows = db.query(
        """
        SELECT [stock_item_id], [name], [item_type], [unit], [current_qty], [min_qty]
        FROM [stock_items]
        ORDER BY [item_type], [name]
        """
    )
    q_low = search.strip().lower()
    result = []
    for row in rows:
        min_q = row["min_qty"]
        cur_q = float(row["current_qty"] or 0.0)
        is_low = min_q is not None and cur_q <= float(min_q) + 1e-9
        row["is_low"] = is_low
        row["deficit_qty"] = round(float(min_q) - cur_q, 3) if is_low else 0.0
        if low_only and not is_low:
            continue
        if q_low and q_low not in str(row["name"]).lower():
            continue
        result.append(row)
    return result


def create_stock_item(
    db: AccessDb,
    name: str,
    item_type: str,
    unit: str,
    current_qty: float,
    min_qty: float | None = None,
) -> int:
    if current_qty < 0:
        raise ServiceValidationError("Текущий остаток не может быть отрицательным.")
    if min_qty is not None and min_qty < 0:
        raise ServiceValidationError("Минимальный остаток не может быть отрицательным.")
    return db.execute_insert(
        """
        INSERT INTO [stock_items] ([name], [item_type], [unit], [current_qty], [min_qty])
        VALUES (?, ?, ?, ?, ?)
        """,
        (name, item_type, unit, current_qty, min_qty),
    )


def update_stock_item(
    db: AccessDb,
    stock_item_id: int,
    name: str,
    item_type: str,
    unit: str,
    current_qty: float,
    min_qty: float | None = None,
) -> None:
    if current_qty < 0:
        raise ServiceValidationError("Текущий остаток не может быть отрицательным.")
    if min_qty is not None and min_qty < 0:
        raise ServiceValidationError("Минимальный остаток не может быть отрицательным.")
    db.execute(
        """
        UPDATE [stock_items]
        SET [name] = ?, [item_type] = ?, [unit] = ?, [current_qty] = ?, [min_qty] = ?
        WHERE [stock_item_id] = ?
        """,
        (name, item_type, unit, current_qty, min_qty, stock_item_id),
    )


def delete_stock_item(db: AccessDb, stock_item_id: int) -> None:
    db.execute("DELETE FROM [stock_items] WHERE [stock_item_id] = ?", (stock_item_id,))


def list_tech_cards(
    db: AccessDb, product_id: int | None = None
) -> list[dict[str, Any]]:
    base_sql = """
        SELECT tc.[tech_card_id], tc.[product_id], p.[name] AS product_name,
               p.[unit] AS product_unit, tc.[stock_item_id],
               s.[name] AS stock_name, s.[unit] AS stock_unit,
               s.[current_qty] AS stock_current_qty, tc.[amount_per_unit]
        FROM ([tech_cards] AS tc
        INNER JOIN [products] AS p ON tc.[product_id] = p.[product_id])
        INNER JOIN [stock_items] AS s ON tc.[stock_item_id] = s.[stock_item_id]
    """
    if product_id is not None:
        return db.query(
            base_sql + " WHERE tc.[product_id] = ? ORDER BY p.[name], s.[name]",
            (product_id,),
        )
    return db.query(base_sql + " ORDER BY p.[name], s.[name]")


def create_tech_card(
    db: AccessDb, product_id: int, stock_item_id: int, amount_per_unit: float
) -> int:
    if amount_per_unit <= 0:
        raise ServiceValidationError("Норма расхода должна быть больше нуля.")
    return db.execute_insert(
        """
        INSERT INTO [tech_cards] ([product_id], [stock_item_id], [amount_per_unit])
        VALUES (?, ?, ?)
        """,
        (product_id, stock_item_id, amount_per_unit),
    )


def update_tech_card(
    db: AccessDb,
    tech_card_id: int,
    product_id: int,
    stock_item_id: int,
    amount_per_unit: float,
) -> None:
    if amount_per_unit <= 0:
        raise ServiceValidationError("Норма расхода должна быть больше нуля.")
    db.execute(
        """
        UPDATE [tech_cards]
        SET [product_id] = ?, [stock_item_id] = ?, [amount_per_unit] = ?
        WHERE [tech_card_id] = ?
        """,
        (product_id, stock_item_id, amount_per_unit, tech_card_id),
    )


def delete_tech_card(db: AccessDb, tech_card_id: int) -> None:
    db.execute("DELETE FROM [tech_cards] WHERE [tech_card_id] = ?", (tech_card_id,))


# ---------------------------------------------------------------------------
# Поставки (Supplies)
# ---------------------------------------------------------------------------


def list_supplies_with_items(db: AccessDb) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    with db.connect() as s:
        supplies = s.query(
            """
            SELECT sp.[supply_id], sp.[supplier_id], sup.[company_name] AS supplier_name,
                   sup.[supply_profile], sp.[employee_id], emp.[full_name] AS employee_name,
                   sp.[supply_date], sp.[total_cost], sp.[status]
            FROM ([supplies] AS sp
            INNER JOIN [suppliers] AS sup ON sp.[supplier_id] = sup.[supplier_id])
            INNER JOIN [employees] AS emp ON sp.[employee_id] = emp.[employee_id]
            ORDER BY sp.[supply_date] DESC, sp.[supply_id] DESC
            """
        )
        items = s.query(
            """
            SELECT si.[supply_item_id], si.[supply_id], si.[stock_item_id],
                   st.[name] AS stock_item_name, st.[unit], si.[quantity],
                   si.[purchase_price], CCur(si.[quantity] * si.[purchase_price]) AS line_cost,
                   si.[expiration_date]
            FROM [supply_items] AS si
            INNER JOIN [stock_items] AS st ON si.[stock_item_id] = st.[stock_item_id]
            ORDER BY si.[supply_id] DESC, si.[supply_item_id]
            """
        )
    items_map: dict[int, list[dict[str, Any]]] = {}
    for item in items:
        items_map.setdefault(int(item["supply_id"]), []).append(item)
    return supplies, items_map


def create_supply(
    db: AccessDb,
    supplier_id: int,
    employee_id: int,
    supply_date: datetime.datetime | None,
    status: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    if status not in SUPPLY_STATUSES:
        raise ServiceValidationError("Недопустимый статус поставки.")
    if not items:
        raise ServiceValidationError("Добавьте хотя бы одну позицию товара в накладную.")

    dt = (supply_date or datetime.datetime.now()).replace(microsecond=0)
    total_cost = Decimal("0.00")
    for it in items:
        if it["quantity"] <= 0:
            raise ServiceValidationError("Количество в поставке должно быть больше нуля.")
        if it["purchase_price"] < Decimal("0.00"):
            raise ServiceValidationError("Закупочная цена не может быть отрицательной.")
        line_cost = (Decimal(str(it["quantity"])) * it["purchase_price"]).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        total_cost += line_cost

    with db.transaction() as s:
        supply_id = s.execute_insert(
            """
            INSERT INTO [supplies] ([supplier_id], [employee_id], [supply_date], [total_cost], [status])
            VALUES (?, ?, ?, ?, ?)
            """,
            (supplier_id, employee_id, dt, total_cost, status),
        )
        for it in items:
            s.execute(
                """
                INSERT INTO [supply_items]
                    ([supply_id], [stock_item_id], [quantity], [purchase_price], [expiration_date])
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    supply_id,
                    int(it["stock_item_id"]),
                    float(it["quantity"]),
                    it["purchase_price"],
                    it.get("expiration_date"),
                ),
            )
            if status == "Принята":
                st = s.query_one(
                    "SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = ?",
                    (int(it["stock_item_id"]),),
                )
                if not st:
                    raise ServiceValidationError("Выбранная складская позиция не найдена.")
                new_qty = round(float(st["current_qty"] or 0.0) + float(it["quantity"]), 3)
                s.execute(
                    "UPDATE [stock_items] SET [current_qty] = ? WHERE [stock_item_id] = ?",
                    (new_qty, int(it["stock_item_id"])),
                )
    return {"supply_id": supply_id, "total_cost": total_cost}


def accept_supply(db: AccessDb, supply_id: int) -> None:
    with db.transaction() as s:
        supply = s.query_one(
            "SELECT [supply_id], [status] FROM [supplies] WHERE [supply_id] = ?",
            (supply_id,),
        )
        if not supply:
            raise ServiceValidationError("Поставка не найдена.")
        if supply["status"] == "Принята":
            raise ServiceValidationError("Поставка уже принята на склад.")
        if supply["status"] == "Отменена":
            raise ServiceValidationError("Нельзя принять отменённую поставку.")
        items = s.query(
            "SELECT [stock_item_id], [quantity] FROM [supply_items] WHERE [supply_id] = ?",
            (supply_id,),
        )
        for it in items:
            st = s.query_one(
                "SELECT [current_qty] FROM [stock_items] WHERE [stock_item_id] = ?",
                (int(it["stock_item_id"]),),
            )
            if st:
                new_qty = round(float(st["current_qty"] or 0.0) + float(it["quantity"]), 3)
                s.execute(
                    "UPDATE [stock_items] SET [current_qty] = ? WHERE [stock_item_id] = ?",
                    (new_qty, int(it["stock_item_id"])),
                )
        s.execute(
            "UPDATE [supplies] SET [status] = ? WHERE [supply_id] = ?",
            ("Принята", supply_id),
        )


# ---------------------------------------------------------------------------
# Справочники (Directories: products, categories, suppliers, employees, customers)
# ---------------------------------------------------------------------------


def list_directory_rows(db: AccessDb, tab: str) -> list[dict[str, Any]]:
    if tab == "products":
        return db.query(
            """
            SELECT p.[product_id], p.[category_id], c.[name] AS category_name,
                   p.[name], p.[product_type], p.[unit], p.[price], p.[abv], p.[is_available]
            FROM [products] AS p
            INNER JOIN [categories] AS c ON p.[category_id] = c.[category_id]
            ORDER BY p.[category_id], p.[name]
            """
        )
    if tab == "categories":
        return db.query(
            "SELECT [category_id], [name], [is_alcohol] FROM [categories] ORDER BY [category_id]"
        )
    if tab == "suppliers":
        return db.query(
            "SELECT [supplier_id], [company_name], [inn], [supply_profile], [phone] FROM [suppliers] ORDER BY [company_name]"
        )
    if tab == "employees":
        return db.query(
            "SELECT [employee_id], [full_name], [role], [phone], [hire_date], [is_active] FROM [employees] ORDER BY [full_name]"
        )
    if tab == "customers":
        return db.query(
            "SELECT [customer_id], [full_name], [phone], [birth_date], [bonus_points] FROM [customers] ORDER BY [full_name]"
        )
    raise ServiceValidationError("Неизвестный справочник.")


def create_directory_row(db: AccessDb, tab: str, data: dict[str, Any]) -> int:
    if tab == "products":
        return db.execute_insert(
            """
            INSERT INTO [products]
                ([category_id], [name], [product_type], [unit], [price], [abv], [is_available])
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["category_id"],
                data["name"],
                data["product_type"],
                data["unit"],
                data["price"],
                data["abv"],
                data["is_available"],
            ),
        )
    if tab == "categories":
        return db.execute_insert(
            "INSERT INTO [categories] ([name], [is_alcohol]) VALUES (?, ?)",
            (data["name"], data["is_alcohol"]),
        )
    if tab == "suppliers":
        return db.execute_insert(
            """
            INSERT INTO [suppliers] ([company_name], [inn], [supply_profile], [phone])
            VALUES (?, ?, ?, ?)
            """,
            (data["company_name"], data["inn"], data["supply_profile"], data["phone"]),
        )
    if tab == "employees":
        return db.execute_insert(
            """
            INSERT INTO [employees] ([full_name], [role], [phone], [hire_date], [is_active])
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                data["full_name"],
                data["role"],
                data["phone"],
                data["hire_date"],
                data["is_active"],
            ),
        )
    if tab == "customers":
        return db.execute_insert(
            """
            INSERT INTO [customers] ([full_name], [phone], [birth_date], [bonus_points])
            VALUES (?, ?, ?, ?)
            """,
            (
                data["full_name"],
                data["phone"],
                data["birth_date"],
                data["bonus_points"],
            ),
        )
    raise ServiceValidationError("Неизвестный справочник.")


def update_directory_row(
    db: AccessDb, tab: str, item_id: int, data: dict[str, Any]
) -> None:
    if tab == "products":
        db.execute(
            """
            UPDATE [products]
            SET [category_id] = ?, [name] = ?, [product_type] = ?, [unit] = ?,
                [price] = ?, [abv] = ?, [is_available] = ?
            WHERE [product_id] = ?
            """,
            (
                data["category_id"],
                data["name"],
                data["product_type"],
                data["unit"],
                data["price"],
                data["abv"],
                data["is_available"],
                item_id,
            ),
        )
        return
    if tab == "categories":
        db.execute(
            "UPDATE [categories] SET [name] = ?, [is_alcohol] = ? WHERE [category_id] = ?",
            (data["name"], data["is_alcohol"], item_id),
        )
        return
    if tab == "suppliers":
        db.execute(
            """
            UPDATE [suppliers]
            SET [company_name] = ?, [inn] = ?, [supply_profile] = ?, [phone] = ?
            WHERE [supplier_id] = ?
            """,
            (
                data["company_name"],
                data["inn"],
                data["supply_profile"],
                data["phone"],
                item_id,
            ),
        )
        return
    if tab == "employees":
        db.execute(
            """
            UPDATE [employees]
            SET [full_name] = ?, [role] = ?, [phone] = ?, [hire_date] = ?, [is_active] = ?
            WHERE [employee_id] = ?
            """,
            (
                data["full_name"],
                data["role"],
                data["phone"],
                data["hire_date"],
                data["is_active"],
                item_id,
            ),
        )
        return
    if tab == "customers":
        db.execute(
            """
            UPDATE [customers]
            SET [full_name] = ?, [phone] = ?, [birth_date] = ?, [bonus_points] = ?
            WHERE [customer_id] = ?
            """,
            (
                data["full_name"],
                data["phone"],
                data["birth_date"],
                data["bonus_points"],
                item_id,
            ),
        )
        return
    raise ServiceValidationError("Неизвестный справочник.")


def delete_directory_row(db: AccessDb, tab: str, item_id: int) -> None:
    pk_map = {
        "products": "product_id",
        "categories": "category_id",
        "suppliers": "supplier_id",
        "employees": "employee_id",
        "customers": "customer_id",
    }
    if tab not in pk_map:
        raise ServiceValidationError("Неизвестный справочник.")
    pk_col = pk_map[tab]
    db.execute(f"DELETE FROM [{tab}] WHERE [{pk_col}] = ?", (item_id,))


# ---------------------------------------------------------------------------
# Управление БД и сохраненные запросы (Database Browser & QueryDefs)
# ---------------------------------------------------------------------------


def get_table_counts(db: AccessDb) -> list[dict[str, Any]]:
    result = []
    with db.connect() as s:
        for meta in DB_TABLES:
            tname = meta["name"]
            cnt = s.query_scalar(f"SELECT COUNT(*) AS cnt FROM [{tname}]")
            result.append({**meta, "count": int(cnt or 0)})
    return result


def browse_table(
    db: AccessDb,
    table_name: str,
    page: int = 1,
    per_page: int = 50,
    show_all: bool = False,
) -> dict[str, Any]:
    if table_name not in DB_TABLES_MAP:
        raise ServiceValidationError(f"Неизвестная таблица: {table_name}")
    meta = DB_TABLES_MAP[table_name]
    pk = meta["pk"]
    columns, rows = db.query_with_columns(f"SELECT * FROM [{table_name}] ORDER BY [{pk}]")
    total_rows = len(rows)
    if show_all:
        return {
            "meta": meta,
            "columns": columns,
            "rows": rows,
            "total_rows": total_rows,
            "page": 1,
            "total_pages": 1,
            "show_all": True,
        }
    total_pages = max(1, (total_rows + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    start = (page - 1) * per_page
    return {
        "meta": meta,
        "columns": columns,
        "rows": rows[start : start + per_page],
        "total_rows": total_rows,
        "page": page,
        "total_pages": total_pages,
        "show_all": False,
    }


def run_saved_query(db: AccessDb, query_name: str) -> dict[str, Any]:
    if query_name not in SAVED_QUERIES_MAP:
        raise ServiceValidationError(f"Неизвестный сохраненный запрос: {query_name}")
    meta = SAVED_QUERIES_MAP[query_name]
    columns, rows = db.query_with_columns(f"SELECT * FROM [{query_name}]")
    return {
        "meta": meta,
        "columns": columns,
        "rows": rows,
        "total_rows": len(rows),
    }


# ---------------------------------------------------------------------------
# Отчеты и экспорт (Reports + CSV / TXT)
# ---------------------------------------------------------------------------


def build_reports_data(
    db: AccessDb,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> dict[str, Any]:
    where_parts = ["o.[status] <> ?"]
    params: list[Any] = ["Отменен"]

    if date_from is not None:
        where_parts.append("o.[created_at] >= ?")
        params.append(datetime.datetime(date_from.year, date_from.month, date_from.day, 0, 0, 0))
    if date_to is not None:
        where_parts.append("o.[created_at] <= ?")
        params.append(datetime.datetime(date_to.year, date_to.month, date_to.day, 23, 59, 59))

    where_sql = " AND ".join(where_parts)

    with db.connect() as s:
        summary_row = s.query_one(
            f"""
            SELECT Count(o.[order_id]) AS orders_count,
                   Sum(o.[total_amount]) AS total_revenue
            FROM [orders] AS o
            WHERE {where_sql}
            """,
            params,
        )
        by_category = s.query(
            f"""
            SELECT c.[category_id], c.[name] AS category_name, c.[is_alcohol],
                   Count(oi.[order_item_id]) AS items_count,
                   Sum(oi.[quantity]) AS total_qty,
                   Sum(CCur(oi.[quantity] * oi.[price_at_sale])) AS total_revenue
            FROM ((categories AS c
            INNER JOIN products AS p ON c.[category_id] = p.[category_id])
            INNER JOIN order_items AS oi ON p.[product_id] = oi.[product_id])
            INNER JOIN orders AS o ON oi.[order_id] = o.[order_id]
            WHERE {where_sql}
            GROUP BY c.[category_id], c.[name], c.[is_alcohol]
            """,
            params,
        )
        by_payment = s.query(
            f"""
            SELECT IIf(o.[payment_method] IS NULL OR o.[payment_method] = '', 'Не указано', o.[payment_method]) AS payment_method,
                   Count(o.[order_id]) AS orders_count,
                   Sum(o.[total_amount]) AS total_revenue
            FROM [orders] AS o
            WHERE {where_sql}
            GROUP BY IIf(o.[payment_method] IS NULL OR o.[payment_method] = '', 'Не указано', o.[payment_method])
            """,
            params,
        )
        top_products = s.query(
            f"""
            SELECT p.[product_id], p.[name] AS product_name, c.[name] AS category_name,
                   p.[unit], Sum(oi.[quantity]) AS total_qty,
                   Sum(CCur(oi.[quantity] * oi.[price_at_sale])) AS total_revenue
            FROM ((order_items AS oi
            INNER JOIN orders AS o ON oi.[order_id] = o.[order_id])
            INNER JOIN products AS p ON oi.[product_id] = p.[product_id])
            INNER JOIN categories AS c ON p.[category_id] = c.[category_id]
            WHERE {where_sql}
            GROUP BY p.[product_id], p.[name], c.[name], p.[unit]
            """,
            params,
        )
        low_stock = s.query(
            """
            SELECT [stock_item_id], [name], [item_type], [unit], [current_qty], [min_qty],
                   Round([min_qty] - [current_qty], 3) AS deficit_qty
            FROM [stock_items]
            WHERE [min_qty] IS NOT NULL AND [current_qty] <= [min_qty]
            ORDER BY ([current_qty] - [min_qty]), [name]
            """
        )

    by_category.sort(key=lambda r: Decimal(r["total_revenue"] or 0), reverse=True)
    by_payment.sort(key=lambda r: Decimal(r["total_revenue"] or 0), reverse=True)
    top_products.sort(key=lambda r: Decimal(r["total_revenue"] or 0), reverse=True)

    orders_count = int((summary_row or {}).get("orders_count") or 0)
    total_revenue = Decimal((summary_row or {}).get("total_revenue") or 0).quantize(
        Decimal("0.01")
    )
    avg_check = (
        (total_revenue / Decimal(orders_count)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if orders_count > 0
        else Decimal("0.00")
    )

    return {
        "summary": {
            "orders_count": orders_count,
            "total_revenue": total_revenue,
            "avg_check": avg_check,
            "low_stock_count": len(low_stock),
        },
        "by_category": by_category,
        "by_payment": by_payment,
        "top_products": top_products,
        "low_stock": low_stock,
    }


def export_report_csv(
    report_data: dict[str, Any],
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    period = (
        f"{date_from.strftime('%d.%m.%Y') if date_from else 'начало'} — "
        f"{date_to.strftime('%d.%m.%Y') if date_to else 'текущая дата'}"
    )
    s = report_data["summary"]
    writer.writerow(["Отчет по продажам и складу", period])
    writer.writerow(["Выручка (руб.)", str(s["total_revenue"]), "Чеков", s["orders_count"], "Средний чек (руб.)", str(s["avg_check"]), "Позиций в дефиците", s["low_stock_count"]])
    writer.writerow([])

    writer.writerow(["1. Выручка по категориям"])
    writer.writerow(["Категория", "Алкоголь", "Строк продаж", "Количество", "Выручка (руб.)"])
    for r in report_data["by_category"]:
        writer.writerow([
            r["category_name"],
            "Да" if r["is_alcohol"] else "Нет",
            r["items_count"],
            round(float(r["total_qty"] or 0), 3),
            Decimal(r["total_revenue"] or 0).quantize(Decimal("0.01")),
        ])
    writer.writerow([])

    writer.writerow(["2. Выручка по способам оплаты"])
    writer.writerow(["Способ оплаты", "Количество чеков", "Выручка (руб.)"])
    for r in report_data["by_payment"]:
        writer.writerow([
            r["payment_method"],
            r["orders_count"],
            Decimal(r["total_revenue"] or 0).quantize(Decimal("0.01")),
        ])
    writer.writerow([])

    writer.writerow(["3. Популярные товары"])
    writer.writerow(["Товар", "Категория", "Ед.", "Продано", "Выручка (руб.)"])
    for r in report_data["top_products"]:
        writer.writerow([
            r["product_name"],
            r["category_name"],
            r["unit"],
            round(float(r["total_qty"] or 0), 3),
            Decimal(r["total_revenue"] or 0).quantize(Decimal("0.01")),
        ])
    writer.writerow([])

    writer.writerow(["4. Дефицит на складе"])
    writer.writerow(["Позиция", "Тип", "Ед.", "Остаток", "Минимум", "Дефицит"])
    for r in report_data["low_stock"]:
        writer.writerow([
            r["name"],
            r["item_type"],
            r["unit"],
            round(float(r["current_qty"] or 0), 3),
            round(float(r["min_qty"] or 0), 3),
            round(float(r["deficit_qty"] or 0), 3),
        ])

    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def export_report_txt(
    report_data: dict[str, Any],
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> bytes:
    period = (
        f"{date_from.strftime('%d.%m.%Y') if date_from else 'начало'} — "
        f"{date_to.strftime('%d.%m.%Y') if date_to else 'текущая дата'}"
    )
    s = report_data["summary"]
    lines = [
        "ОТЧЕТ МАГАЗИНА РАЗЛИВНОГО ПИВА И ШАУРМЫ",
        f"Период: {period}",
        f"Сформирован: {datetime.datetime.now().strftime('%d.%m.%Y %H:%M:%S')}",
        "=" * 70,
        f"Общая выручка (без отмен): {s['total_revenue']:.2f} руб.",
        f"Количество чеков: {s['orders_count']}",
        f"Средний чек: {s['avg_check']:.2f} руб.",
        f"Позиций с низким остатком: {s['low_stock_count']}",
        "",
        "1. ВЫРУЧКА ПО КАТЕГОРИЯМ",
        "-" * 70,
    ]
    for r in report_data["by_category"]:
        rev = Decimal(r["total_revenue"] or 0).quantize(Decimal("0.01"))
        lines.append(
            f"  {r['category_name']:<25} | строк: {r['items_count']:<4} | кол-во: {float(r['total_qty'] or 0):<8.2f} | {rev:>10.2f} руб."
        )
    lines.extend(["", "2. ВЫРУЧКА ПО СПОСОБАМ ОПЛАТЫ", "-" * 70])
    for r in report_data["by_payment"]:
        rev = Decimal(r["total_revenue"] or 0).quantize(Decimal("0.01"))
        lines.append(
            f"  {r['payment_method']:<20} | чеков: {r['orders_count']:<5} | {rev:>10.2f} руб."
        )
    lines.extend(["", "3. ТОП ТОВАРОВ ПО ВЫРУЧКЕ", "-" * 70])
    for r in report_data["top_products"]:
        rev = Decimal(r["total_revenue"] or 0).quantize(Decimal("0.01"))
        lines.append(
            f"  {r['product_name']:<35} | {float(r['total_qty'] or 0):>7.2f} {r['unit']:<5} | {rev:>10.2f} руб."
        )
    lines.extend(["", "4. СКЛАДСКИЕ ПОЗИЦИИ С НИЗКИМ ОСТАТКОМ", "-" * 70])
    for r in report_data["low_stock"]:
        lines.append(
            f"  {r['name']:<38} | ост: {float(r['current_qty'] or 0):.2f} / мин: {float(r['min_qty'] or 0):.2f} {r['unit']} (дефицит: {float(r['deficit_qty'] or 0):.2f})"
        )
    lines.append("")
    return "\r\n".join(lines).encode("utf-8")
