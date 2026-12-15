"""Главный модуль Flask-приложения информационной системы пивного магазина."""

from __future__ import annotations

import datetime
import os
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from flask import (
    Flask,
    Response,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from web import services
from web.db import AccessDb, DbError
from web.services import (
    ServiceValidationError,
    clean_str,
    parse_date,
    parse_datetime,
    parse_decimal,
    parse_float,
    parse_int,
)

DIRECTORY_TABS: list[tuple[str, str]] = [
    ("products", "Товары"),
    ("categories", "Категории"),
    ("suppliers", "Поставщики"),
    ("employees", "Сотрудники"),
    ("customers", "Покупатели"),
]
DIRECTORY_PK_MAP = {
    "products": "product_id",
    "categories": "category_id",
    "suppliers": "supplier_id",
    "employees": "employee_id",
    "customers": "customer_id",
}


def default_db_path() -> str:
    env_path = os.environ.get("BEERSHOP_DB_PATH", "").strip()
    if env_path:
        return os.path.abspath(env_path)
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "database", "BeerShop.accdb")
    )


def get_db() -> AccessDb:
    return AccessDb(current_app.config["DB_PATH"])


def _safe_next_url(fallback_endpoint: str, **values: Any) -> str:
    next_url = request.form.get("next", "").strip()
    if next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return url_for(fallback_endpoint, **values)


def _parse_directory_payload(tab: str, form: Any) -> dict[str, Any]:
    if tab == "products":
        return {
            "category_id": parse_int(form.get("category_id"), "Категория", min_val=1),
            "name": clean_str(form.get("name"), "Название товара", required=True, max_len=150),
            "product_type": clean_str(
                form.get("product_type"), "Тип товара", required=True, max_len=30
            ),
            "unit": clean_str(form.get("unit"), "Единица измерения", required=True, max_len=15),
            "price": parse_decimal(form.get("price"), "Цена", min_val=Decimal("0.00")),
            "abv": parse_float(
                form.get("abv"), "Крепость (ABV %)", min_val=0.0, required=False
            ),
            "is_available": form.get("is_available") == "1",
        }
    if tab == "categories":
        return {
            "name": clean_str(form.get("name"), "Название категории", required=True, max_len=100),
            "is_alcohol": form.get("is_alcohol") == "1",
        }
    if tab == "suppliers":
        return {
            "company_name": clean_str(
                form.get("company_name"), "Наименование компании", required=True, max_len=150
            ),
            "inn": clean_str(form.get("inn"), "ИНН", required=False, max_len=12),
            "supply_profile": clean_str(
                form.get("supply_profile"), "Профиль поставок", required=False, max_len=50
            ),
            "phone": clean_str(form.get("phone"), "Телефон", required=False, max_len=20),
        }
    if tab == "employees":
        return {
            "full_name": clean_str(form.get("full_name"), "ФИО сотрудника", required=True, max_len=150),
            "role": clean_str(form.get("role"), "Должность", required=True, max_len=50),
            "phone": clean_str(form.get("phone"), "Телефон", required=False, max_len=20),
            "hire_date": parse_date(form.get("hire_date"), "Дата приема", required=False),
            "is_active": form.get("is_active") == "1",
        }
    if tab == "customers":
        return {
            "full_name": clean_str(form.get("full_name"), "ФИО покупателя", required=False, max_len=150),
            "phone": clean_str(form.get("phone"), "Телефон", required=False, max_len=20),
            "birth_date": parse_date(form.get("birth_date"), "Дата рождения", required=False),
            "bonus_points": parse_int(
                form.get("bonus_points") or "0", "Бонусные баллы", min_val=0
            ),
        }
    raise ServiceValidationError("Неизвестный справочник.")


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["SECRET_KEY"] = os.environ.get(
        "BEERSHOP_SECRET_KEY", "beershop-local-secret-2026"
    )
    app.config["DB_PATH"] = default_db_path()
    if test_config:
        app.config.update(test_config)

    # ------------------------------------------------------------------
    # Jinja фильтры и глобальный контекст
    # ------------------------------------------------------------------

    @app.template_filter("money")
    def fmt_money(val: Any) -> str:
        if val is None:
            return "—"
        dec = Decimal(str(val)).quantize(Decimal("0.01"))
        return f"{dec:.2f} ₽"

    @app.template_filter("qty")
    def fmt_qty(val: Any) -> str:
        if val is None:
            return "—"
        num = float(val)
        if abs(num - round(num)) < 1e-6:
            return str(int(round(num)))
        return f"{num:.3f}".rstrip("0").rstrip(".")

    @app.template_filter("dt")
    def fmt_dt(val: Any) -> str:
        if val is None:
            return "—"
        if isinstance(val, datetime.datetime):
            return val.strftime("%d.%m.%Y %H:%M")
        if isinstance(val, datetime.date):
            return val.strftime("%d.%m.%Y")
        return str(val)

    @app.template_filter("date_only")
    def fmt_date_only(val: Any) -> str:
        if val is None:
            return ""
        if isinstance(val, (datetime.datetime, datetime.date)):
            return val.strftime("%Y-%m-%d")
        return str(val)

    @app.template_filter("cell_val")
    def fmt_cell_val(val: Any) -> str:
        if val is None:
            return "NULL"
        if isinstance(val, bool):
            return "Да" if val else "Нет"
        if isinstance(val, datetime.datetime):
            if val.hour == 0 and val.minute == 0 and val.second == 0:
                return val.strftime("%d.%m.%Y")
            return val.strftime("%d.%m.%Y %H:%M:%S")
        if isinstance(val, Decimal):
            return f"{val.quantize(Decimal('0.01'))}"
        if isinstance(val, float):
            return f"{val:.3f}".rstrip("0").rstrip(".") if abs(val - round(val)) > 1e-6 else str(int(round(val)))
        return str(val)

    @app.context_processor
    def inject_layout_globals() -> dict[str, Any]:
        return {
            "db_filename": os.path.basename(app.config["DB_PATH"]),
            "now_input_dt": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M"),
        }

    # ------------------------------------------------------------------
    # 1. Касса и чеки
    # ------------------------------------------------------------------

    @app.route("/")
    @app.route("/pos")
    def pos() -> str:
        db = get_db()
        cat_raw = request.args.get("category_id", "").strip()
        category_id = int(cat_raw) if cat_raw.isdigit() else None
        search = request.args.get("q", "").strip()
        order_status = request.args.get("order_status", "Все").strip() or "Все"

        ctx = services.get_pos_context(
            db,
            category_id=category_id,
            search=search,
            order_status=order_status,
        )
        cart_info = services.enrich_cart(session.get("cart", []))
        return render_template(
            "pos.html",
            active_nav="pos",
            selected_category_id=category_id,
            search=search,
            order_status=order_status,
            cart=cart_info,
            **ctx,
        )

    @app.post("/pos/cart/add")
    def pos_cart_add() -> Any:
        db = get_db()
        try:
            product_id = parse_int(request.form.get("product_id"), "Товар", min_val=1)
            preset_raw = (request.form.get("preset_qty") or "").strip()
            qty_raw = preset_raw if preset_raw else request.form.get("quantity")
            quantity = parse_float(
                qty_raw, "Количество", min_val=0.0, exclusive_min=True
            )
            tap_id = parse_int(request.form.get("tap_id"), "Кран", min_val=1, required=False)
            cart = session.get("cart", [])
            updated = services.validate_add_to_cart(db, cart, product_id, quantity, tap_id)
            session["cart"] = updated
            session.modified = True
            flash("Позиция добавлена в текущий чек.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")

        return redirect(
            url_for(
                "pos",
                category_id=request.form.get("filter_category_id", "") or None,
                q=request.form.get("filter_q", "") or None,
                order_status=request.form.get("filter_order_status", "") or None,
            )
        )

    @app.post("/pos/cart/remove/<int:idx>")
    def pos_cart_remove(idx: int) -> Any:
        cart = list(session.get("cart", []))
        if 0 <= idx < len(cart):
            cart.pop(idx)
            session["cart"] = cart
            session.modified = True
            flash("Позиция удалена из чека.", "info")
        return redirect(url_for("pos"))

    @app.post("/pos/cart/clear")
    def pos_cart_clear() -> Any:
        session["cart"] = []
        session.modified = True
        flash("Корзина очищена.", "info")
        return redirect(url_for("pos"))

    @app.post("/pos/checkout")
    def pos_checkout() -> Any:
        db = get_db()
        cart = session.get("cart", [])
        try:
            employee_id = parse_int(request.form.get("employee_id"), "Кассир", min_val=1)
            customer_id = parse_int(
                request.form.get("customer_id"), "Покупатель", min_val=1, required=False
            )
            payment_method = clean_str(
                request.form.get("payment_method"), "Способ оплаты", required=True
            )
            redeem_points = (
                parse_int(
                    request.form.get("redeem_points") or "0",
                    "Списание бонусов",
                    min_val=0,
                )
                or 0
            )
            confirm_18 = request.form.get("confirm_18") == "1"
            initial_status = (
                request.form.get("initial_status", "Готовится").strip() or "Готовится"
            )

            result = services.checkout_order(
                db,
                cart=cart,
                employee_id=employee_id,
                customer_id=customer_id,
                payment_method=payment_method,
                confirm_18=confirm_18,
                redeem_points=redeem_points,
                initial_status=initial_status,
            )
            session["cart"] = []
            session.modified = True
            msg = (
                f"Чек №{result['order_id']} успешно оформлен на сумму {result['total_amount']:.2f} ₽."
            )
            if customer_id is not None:
                msg += f" Начислено бонусов: {result['accrued_points']}."
            flash(msg, "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("pos"))

    @app.route("/orders")
    def orders_list() -> str:
        db = get_db()
        status_filter = request.args.get("status", "Все").strip() or "Все"
        orders = services.list_orders(db, status_filter=status_filter)
        return render_template(
            "orders.html",
            active_nav="orders",
            orders=orders,
            status_filter=status_filter,
            order_statuses=services.ORDER_STATUSES,
        )

    @app.route("/orders/<int:order_id>")
    def order_detail(order_id: int) -> Any:
        db = get_db()
        order, items = services.get_order_detail(db, order_id)
        if not order:
            flash(f"Заказ №{order_id} не найден.", "error")
            return redirect(url_for("orders_list"))
        return render_template(
            "order_detail.html",
            active_nav="orders",
            order=order,
            items=items,
            order_statuses=services.ORDER_STATUSES,
        )

    @app.post("/orders/<int:order_id>/status")
    def order_status_update(order_id: int) -> Any:
        db = get_db()
        try:
            new_status = clean_str(request.form.get("status"), "Статус заказа", required=True)
            services.update_order_status(db, order_id, new_status)
            flash(f"Статус заказа №{order_id} обновлён: {new_status}.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(_safe_next_url("orders_list"))

    # ------------------------------------------------------------------
    # 2. Пивные краны
    # ------------------------------------------------------------------

    @app.route("/taps")
    def taps_page() -> str:
        db = get_db()
        taps = services.list_taps(db)
        beers = services.list_beer_products(db)
        kegs = services.list_keg_stock_items(db)
        edit_id = parse_int(request.args.get("edit"), "Кран", required=False)
        edit_tap = next((t for t in taps if t["tap_id"] == edit_id), None) if edit_id else None
        return render_template(
            "taps.html",
            active_nav="taps",
            taps=taps,
            beers=beers,
            kegs=kegs,
            tap_statuses=services.TAP_STATUSES,
            edit_tap=edit_tap,
        )

    @app.post("/taps/create")
    def taps_create() -> Any:
        db = get_db()
        try:
            tap_number = parse_int(request.form.get("tap_number"), "Номер крана", min_val=1)
            product_id = parse_int(
                request.form.get("product_id"), "Сорт пива", min_val=1, required=False
            )
            keg_volume_l = parse_float(
                request.form.get("keg_volume_l"),
                "Объём кеги (л)",
                min_val=0.0,
                exclusive_min=True,
                required=False,
            )
            status = clean_str(request.form.get("status") or "Свободен", "Статус", required=True)
            services.create_tap(db, tap_number, product_id, keg_volume_l, status)
            flash(f"Кран №{tap_number} добавлен.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("taps_page"))

    @app.post("/taps/<int:tap_id>/connect")
    def taps_connect(tap_id: int) -> Any:
        db = get_db()
        try:
            product_id = parse_int(request.form.get("product_id"), "Сорт пива", min_val=1)
            keg_volume_l = parse_float(
                request.form.get("keg_volume_l"),
                "Объём кеги (л)",
                min_val=0.0,
                exclusive_min=True,
            )
            stock_item_id = parse_int(
                request.form.get("stock_item_id"),
                "Кега на складе",
                min_val=1,
                required=False,
            )
            services.connect_keg_to_tap(db, tap_id, product_id, keg_volume_l, stock_item_id)
            flash("Новая кега подключена к крану.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("taps_page"))

    @app.post("/taps/<int:tap_id>/status")
    def taps_status(tap_id: int) -> Any:
        db = get_db()
        try:
            status = clean_str(request.form.get("status"), "Статус крана", required=True)
            services.set_tap_status(db, tap_id, status)
            flash(f"Статус крана обновлён на «{status}».", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("taps_page"))

    @app.post("/taps/<int:tap_id>/free")
    def taps_free(tap_id: int) -> Any:
        db = get_db()
        try:
            services.free_tap(db, tap_id)
            flash("Кран освобождён и переведён в статус «Свободен».", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("taps_page"))

    @app.post("/taps/<int:tap_id>/edit")
    def taps_edit(tap_id: int) -> Any:
        db = get_db()
        try:
            tap_number = parse_int(request.form.get("tap_number"), "Номер крана", min_val=1)
            product_id = parse_int(
                request.form.get("product_id"), "Сорт пива", min_val=1, required=False
            )
            keg_volume_l = parse_float(
                request.form.get("keg_volume_l"),
                "Объём кеги (л)",
                min_val=0.0,
                exclusive_min=True,
                required=False,
            )
            remaining_volume_l = parse_float(
                request.form.get("remaining_volume_l"),
                "Остаток (л)",
                min_val=0.0,
                required=False,
            )
            status = clean_str(request.form.get("status"), "Статус крана", required=True)
            services.update_tap(
                db, tap_id, tap_number, product_id, keg_volume_l, remaining_volume_l, status
            )
            flash(f"Параметры крана №{tap_number} сохранены.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("taps_page"))

    @app.post("/taps/<int:tap_id>/delete")
    def taps_delete(tap_id: int) -> Any:
        db = get_db()
        try:
            services.delete_tap(db, tap_id)
            flash("Кран удалён.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("taps_page"))

    # ------------------------------------------------------------------
    # 3. Склад и техкарты
    # ------------------------------------------------------------------

    @app.route("/warehouse")
    def warehouse_page() -> str:
        db = get_db()
        low_only = request.args.get("low_only") == "1"
        search = request.args.get("q", "").strip()
        prod_raw = request.args.get("product_id", "").strip()
        filter_product_id = int(prod_raw) if prod_raw.isdigit() else None

        stock_items = services.list_stock_items(db, low_only=low_only, search=search)
        all_stock_items = services.list_stock_items(db)
        tech_cards = services.list_tech_cards(db, product_id=filter_product_id)
        all_products = services.list_directory_rows(db, "products")

        edit_stock_id = parse_int(
            request.args.get("edit_stock"), "Складская позиция", required=False
        )
        edit_stock = (
            next((s for s in all_stock_items if s["stock_item_id"] == edit_stock_id), None)
            if edit_stock_id
            else None
        )
        edit_tc_id = parse_int(request.args.get("edit_tc"), "Техкарта", required=False)
        edit_tc = (
            next((tc for tc in tech_cards if tc["tech_card_id"] == edit_tc_id), None)
            if edit_tc_id
            else None
        )
        if edit_tc_id and edit_tc is None:
            all_tcs = services.list_tech_cards(db)
            edit_tc = next((tc for tc in all_tcs if tc["tech_card_id"] == edit_tc_id), None)

        return render_template(
            "warehouse.html",
            active_nav="warehouse",
            stock_items=stock_items,
            all_stock_items=all_stock_items,
            tech_cards=tech_cards,
            all_products=all_products,
            low_only=low_only,
            search=search,
            filter_product_id=filter_product_id,
            stock_types=services.STOCK_ITEM_TYPES,
            edit_stock=edit_stock,
            edit_tc=edit_tc,
        )

    @app.post("/warehouse/stock/create")
    def warehouse_stock_create() -> Any:
        db = get_db()
        try:
            name = clean_str(request.form.get("name"), "Наименование", required=True, max_len=150)
            item_type = clean_str(request.form.get("item_type"), "Тип", required=True, max_len=30)
            unit = clean_str(request.form.get("unit"), "Ед. изм.", required=True, max_len=15)
            current_qty = parse_float(request.form.get("current_qty"), "Текущий остаток", min_val=0.0)
            min_qty = parse_float(
                request.form.get("min_qty"), "Мин. остаток", min_val=0.0, required=False
            )
            services.create_stock_item(db, name, item_type, unit, current_qty, min_qty)
            flash(f"Позиция «{name}» добавлена на склад.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("warehouse_page"))

    @app.post("/warehouse/stock/<int:stock_item_id>/edit")
    def warehouse_stock_edit(stock_item_id: int) -> Any:
        db = get_db()
        try:
            name = clean_str(request.form.get("name"), "Наименование", required=True, max_len=150)
            item_type = clean_str(request.form.get("item_type"), "Тип", required=True, max_len=30)
            unit = clean_str(request.form.get("unit"), "Ед. изм.", required=True, max_len=15)
            current_qty = parse_float(request.form.get("current_qty"), "Текущий остаток", min_val=0.0)
            min_qty = parse_float(
                request.form.get("min_qty"), "Мин. остаток", min_val=0.0, required=False
            )
            services.update_stock_item(
                db, stock_item_id, name, item_type, unit, current_qty, min_qty
            )
            flash(f"Складская позиция «{name}» обновлена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("warehouse_page"))

    @app.post("/warehouse/stock/<int:stock_item_id>/delete")
    def warehouse_stock_delete(stock_item_id: int) -> Any:
        db = get_db()
        try:
            services.delete_stock_item(db, stock_item_id)
            flash("Складская позиция удалена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("warehouse_page"))

    @app.post("/warehouse/tech-cards/create")
    def warehouse_tc_create() -> Any:
        db = get_db()
        try:
            product_id = parse_int(request.form.get("product_id"), "Товар", min_val=1)
            stock_item_id = parse_int(request.form.get("stock_item_id"), "Ингредиент", min_val=1)
            amount = parse_float(
                request.form.get("amount_per_unit"),
                "Расход на единицу",
                min_val=0.0,
                exclusive_min=True,
            )
            services.create_tech_card(db, product_id, stock_item_id, amount)
            flash("Строка технологической карты добавлена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("warehouse_page"))

    @app.post("/warehouse/tech-cards/<int:tech_card_id>/edit")
    def warehouse_tc_edit(tech_card_id: int) -> Any:
        db = get_db()
        try:
            product_id = parse_int(request.form.get("product_id"), "Товар", min_val=1)
            stock_item_id = parse_int(request.form.get("stock_item_id"), "Ингредиент", min_val=1)
            amount = parse_float(
                request.form.get("amount_per_unit"),
                "Расход на единицу",
                min_val=0.0,
                exclusive_min=True,
            )
            services.update_tech_card(db, tech_card_id, product_id, stock_item_id, amount)
            flash("Технологическая карта обновлена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("warehouse_page"))

    @app.post("/warehouse/tech-cards/<int:tech_card_id>/delete")
    def warehouse_tc_delete(tech_card_id: int) -> Any:
        db = get_db()
        try:
            services.delete_tech_card(db, tech_card_id)
            flash("Строка техкарты удалена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("warehouse_page"))

    # ------------------------------------------------------------------
    # 4. Поставки
    # ------------------------------------------------------------------

    @app.route("/supplies")
    def supplies_page() -> str:
        from .project_api import load_extra, load_usd_rate, usd_rate

        db = get_db()
        supplies, items_map = services.list_supplies_with_items(db)
        suppliers = services.list_directory_rows(db, "suppliers")
        employees = services.list_directory_rows(db, "employees")
        stock_items = services.list_stock_items(db)
        rate_info = load_usd_rate()
        extra = load_extra(usd_rate) if request.args.get("extra") == "1" else None
        return render_template(
            "supplies.html",
            active_nav="supplies",
            supplies=supplies,
            items_map=items_map,
            suppliers=suppliers,
            employees=[e for e in employees if e["is_active"]],
            stock_items=stock_items,
            supply_statuses=services.SUPPLY_STATUSES,
            rate_info=rate_info,
            extra=extra,
        )

    @app.post("/supplies/create")
    def supplies_create() -> Any:
        from .project_api import load_usd_rate

        db = get_db()
        try:
            supplier_id = parse_int(request.form.get("supplier_id"), "Поставщик", min_val=1)
            employee_id = parse_int(request.form.get("employee_id"), "Приёмщик", min_val=1)
            supply_date = parse_datetime(
                request.form.get("supply_date"), "Дата поставки", required=False
            )
            status = clean_str(request.form.get("status") or "Принята", "Статус", required=True)

            raw_stocks = request.form.getlist("stock_item_id")
            raw_qtys = request.form.getlist("quantity")
            raw_prices = request.form.getlist("purchase_price")
            raw_prices_usd = request.form.getlist("purchase_price_usd")
            raw_exps = request.form.getlist("expiration_date")

            row_count = max(
                len(raw_stocks),
                len(raw_qtys),
                len(raw_prices),
                len(raw_prices_usd),
                len(raw_exps),
            )
            cached_rate_info: dict[str, Any] | None = None
            parsed_items: list[dict[str, Any]] = []
            for i in range(row_count):
                s_val = raw_stocks[i].strip() if i < len(raw_stocks) else ""
                q_val = raw_qtys[i].strip() if i < len(raw_qtys) else ""
                p_val = raw_prices[i].strip() if i < len(raw_prices) else ""
                pu_val = raw_prices_usd[i].strip() if i < len(raw_prices_usd) else ""
                e_val = raw_exps[i].strip() if i < len(raw_exps) else ""
                if not s_val and not q_val and not p_val and not pu_val:
                    continue
                sid = parse_int(s_val, f"Товар (строка {i + 1})", min_val=1)
                qty = parse_float(
                    q_val, f"Количество (строка {i + 1})", min_val=0.0, exclusive_min=True
                )
                if p_val:
                    price = parse_decimal(
                        p_val, f"Закупочная цена (строка {i + 1})", min_val=Decimal("0.00")
                    )
                elif pu_val:
                    usd_price = parse_decimal(
                        pu_val,
                        f"Закупочная цена в USD (строка {i + 1})",
                        min_val=Decimal("0.00"),
                    )
                    if cached_rate_info is None:
                        cached_rate_info = load_usd_rate()
                    if not cached_rate_info.get("rate"):
                        raise ServiceValidationError(
                            cached_rate_info.get("error")
                            or "Не удалось получить курс USD для пересчета закупочной цены."
                        )
                    price = (usd_price * Decimal(str(cached_rate_info["rate"]))).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                else:
                    price = parse_decimal(
                        "", f"Закупочная цена (строка {i + 1})", min_val=Decimal("0.00")
                    )
                exp_dt = parse_date(e_val, f"Срок годности (строка {i + 1})", required=False)
                parsed_items.append(
                    {
                        "stock_item_id": sid,
                        "quantity": qty,
                        "purchase_price": price,
                        "expiration_date": exp_dt,
                    }
                )

            res = services.create_supply(
                db, supplier_id, employee_id, supply_date, status, parsed_items
            )
            flash(
                f"Поставка №{res['supply_id']} на сумму {res['total_cost']:.2f} ₽ сохранена.",
                "success",
            )
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("supplies_page"))

    @app.post("/supplies/<int:supply_id>/accept")
    def supplies_accept(supply_id: int) -> Any:
        db = get_db()
        try:
            services.accept_supply(db, supply_id)
            flash(f"Поставка №{supply_id} принята, остатки на складе увеличены.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("supplies_page"))

    # ------------------------------------------------------------------
    # 5. Справочники
    # ------------------------------------------------------------------

    @app.route("/directories")
    @app.route("/directories/<tab>")
    def directories_page(tab: str = "products") -> Any:
        if tab not in DIRECTORY_PK_MAP:
            flash("Неизвестный раздел справочника.", "error")
            return redirect(url_for("directories_page", tab="products"))
        db = get_db()
        rows = services.list_directory_rows(db, tab)
        categories = services.list_directory_rows(db, "categories") if tab == "products" else []

        edit_id = parse_int(request.args.get("edit"), "Запись", required=False)
        pk_col = DIRECTORY_PK_MAP[tab]
        edit_row = (
            next((r for r in rows if int(r[pk_col]) == edit_id), None)
            if edit_id
            else None
        )

        return render_template(
            "directories.html",
            active_nav="directories",
            tabs=DIRECTORY_TABS,
            current_tab=tab,
            rows=rows,
            categories=categories,
            product_types=services.PRODUCT_TYPES,
            employee_roles=services.EMPLOYEE_ROLES,
            edit_row=edit_row,
        )

    @app.post("/directories/<tab>/create")
    def directories_create(tab: str) -> Any:
        if tab not in DIRECTORY_PK_MAP:
            flash("Неизвестный справочник.", "error")
            return redirect(url_for("directories_page", tab="products"))
        db = get_db()
        try:
            payload = _parse_directory_payload(tab, request.form)
            new_id = services.create_directory_row(db, tab, payload)
            flash(f"Запись (ID {new_id}) успешно добавлена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("directories_page", tab=tab))

    @app.post("/directories/<tab>/<int:item_id>/edit")
    def directories_edit(tab: str, item_id: int) -> Any:
        if tab not in DIRECTORY_PK_MAP:
            flash("Неизвестный справочник.", "error")
            return redirect(url_for("directories_page", tab="products"))
        db = get_db()
        try:
            payload = _parse_directory_payload(tab, request.form)
            services.update_directory_row(db, tab, item_id, payload)
            flash("Изменения сохранены.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("directories_page", tab=tab))

    @app.post("/directories/<tab>/<int:item_id>/delete")
    def directories_delete(tab: str, item_id: int) -> Any:
        if tab not in DIRECTORY_PK_MAP:
            flash("Неизвестный справочник.", "error")
            return redirect(url_for("directories_page", tab="products"))
        db = get_db()
        try:
            services.delete_directory_row(db, tab, item_id)
            flash("Запись удалена.", "success")
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("directories_page", tab=tab))

    # ------------------------------------------------------------------
    # 6. Управление БД и запросы
    # ------------------------------------------------------------------

    @app.route("/database")
    def database_page() -> str:
        db = get_db()
        table_counts = services.get_table_counts(db)
        selected_query = request.args.get("query", "").strip()
        selected_table = request.args.get("table", "").strip()

        if not selected_query and not selected_table:
            selected_table = "products"

        query_result = None
        table_result = None
        try:
            if selected_query:
                query_result = services.run_saved_query(db, selected_query)
            elif selected_table:
                page = parse_int(request.args.get("page") or "1", "Страница", min_val=1) or 1
                show_all = request.args.get("all") == "1"
                table_result = services.browse_table(
                    db, selected_table, page=page, per_page=50, show_all=show_all
                )
        except (ServiceValidationError, DbError) as exc:
            flash(str(exc), "error")

        return render_template(
            "database.html",
            active_nav="database",
            table_counts=table_counts,
            saved_queries=services.SAVED_QUERIES,
            selected_table=selected_table,
            selected_query=selected_query,
            table_result=table_result,
            query_result=query_result,
        )

    # ------------------------------------------------------------------
    # 7. Отчеты и экспорт
    # ------------------------------------------------------------------

    @app.route("/reports")
    def reports_page() -> str:
        db = get_db()
        date_from_raw = request.args.get("date_from", "").strip()
        date_to_raw = request.args.get("date_to", "").strip()
        date_from = None
        date_to = None
        try:
            date_from = parse_date(date_from_raw, "Дата с", required=False)
            date_to = parse_date(date_to_raw, "Дата по", required=False)
        except ServiceValidationError as exc:
            flash(str(exc), "error")
            date_from_raw = ""
            date_to_raw = ""

        data = services.build_reports_data(db, date_from=date_from, date_to=date_to)
        return render_template(
            "reports.html",
            active_nav="reports",
            date_from=date_from_raw,
            date_to=date_to_raw,
            **data,
        )

    @app.route("/reports/export/<fmt>")
    def reports_export(fmt: str) -> Any:
        db = get_db()
        date_from = None
        date_to = None
        try:
            date_from = parse_date(request.args.get("date_from", ""), "Дата с", required=False)
            date_to = parse_date(request.args.get("date_to", ""), "Дата по", required=False)
        except ServiceValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("reports_page"))

        data = services.build_reports_data(db, date_from=date_from, date_to=date_to)
        stamp = datetime.date.today().strftime("%Y%m%d")
        if fmt == "csv":
            payload = services.export_report_csv(data, date_from=date_from, date_to=date_to)
            return Response(
                payload,
                mimetype="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="beershop_report_{stamp}.csv"'
                },
            )
        if fmt == "txt":
            payload = services.export_report_txt(data, date_from=date_from, date_to=date_to)
            return Response(
                payload,
                mimetype="text/plain; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="beershop_report_{stamp}.txt"'
                },
            )
        flash("Неподдерживаемый формат экспорта.", "error")
        return redirect(url_for("reports_page"))

    return app


if __name__ == "__main__":
    application = create_app()
    port = int(os.environ.get("PORT", "5000"))
    application.run(host="127.0.0.1", port=port, debug=False, threaded=True)
