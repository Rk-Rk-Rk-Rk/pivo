/* Клиентский прогрессивный JS: сохранение прокрутки таблиц, скрытие баннеров, POS и поставки */

document.addEventListener("DOMContentLoaded", function () {
    var pageKeyPrefix = "beershop_scroll:" + window.location.pathname + ":";

    // 1. Восстановление и сохранение позиции прокрутки внутри .table-scroll / .panel-scroll
    var scrollContainers = document.querySelectorAll("[data-scroll-key]");
    scrollContainers.forEach(function (el) {
        var key = pageKeyPrefix + el.getAttribute("data-scroll-key");
        try {
            var saved = sessionStorage.getItem(key);
            if (saved !== null) {
                el.scrollTop = parseInt(saved, 10) || 0;
            }
            el.addEventListener(
                "scroll",
                function () {
                    try {
                        sessionStorage.setItem(key, String(el.scrollTop));
                    } catch (e) {}
                },
                { passive: true }
            );
        } catch (e) {}
    });

    // 2. Закрытие flash-уведомлений без сдвига страницы
    document.querySelectorAll(".flash-close").forEach(function (btn) {
        btn.addEventListener("click", function () {
            var banner = btn.closest(".flash");
            if (banner) banner.remove();
        });
    });

    // 2.5 Касса: клавиша Enter в поле «своё» отправляет кнопку «В чек», а не пресет 0.5 л
    document.querySelectorAll(".qty-custom-input").forEach(function (inp) {
        inp.addEventListener("keydown", function (ev) {
            if (ev.key === "Enter") {
                ev.preventDefault();
                var form = inp.closest("form");
                var customBtn = form ? form.querySelector(".btn-custom-qty") : null;
                if (customBtn) {
                    customBtn.click();
                }
            }
        });
    });

    // 3. Поставка: динамическое добавление/удаление строк и конвертация ₽ <-> $
    var supplyForm = document.getElementById("supply-create-form");
    var addSupplyRowBtn = document.getElementById("btn-add-supply-row");
    var supplyRowsContainer = document.getElementById("supply-rows-body");
    var supplyTotalEl = document.getElementById("supply-draft-total");

    function updateSupplyDraftTotal() {
        if (!supplyRowsContainer || !supplyTotalEl) return;
        var rate = supplyForm ? parseFloat(supplyForm.getAttribute("data-usd-rate")) : NaN;
        var totalRub = 0;
        supplyRowsContainer.querySelectorAll("tr.supply-item-row").forEach(function (row) {
            var qEl = row.querySelector(".supply-qty");
            var pEl = row.querySelector(".supply-price-rub");
            var qty = qEl ? parseFloat(String(qEl.value).replace(",", ".")) : NaN;
            var price = pEl ? parseFloat(String(pEl.value).replace(",", ".")) : NaN;
            if (!Number.isNaN(qty) && qty > 0 && !Number.isNaN(price) && price >= 0) {
                totalRub += qty * price;
            }
        });
        var text = "Итого: " + totalRub.toFixed(2) + " ₽";
        if (!Number.isNaN(rate) && rate > 0) {
            text += " (≈ " + (totalRub / rate).toFixed(2) + " $)";
        }
        supplyTotalEl.textContent = text;
    }

    if (addSupplyRowBtn && supplyRowsContainer) {
        addSupplyRowBtn.addEventListener("click", function () {
            var firstRow = supplyRowsContainer.querySelector("tr.supply-item-row");
            if (!firstRow) return;
            var clone = firstRow.cloneNode(true);
            clone.querySelectorAll("input, select").forEach(function (el) {
                if (el.tagName === "SELECT") el.selectedIndex = 0;
                else el.value = "";
            });
            supplyRowsContainer.appendChild(clone);
            updateSupplyDraftTotal();
        });

        supplyRowsContainer.addEventListener("click", function (ev) {
            if (ev.target && ev.target.classList.contains("btn-remove-supply-row")) {
                var rows = supplyRowsContainer.querySelectorAll("tr.supply-item-row");
                var row = ev.target.closest("tr.supply-item-row");
                if (rows.length > 1) {
                    row.remove();
                } else if (row) {
                    row.querySelectorAll("input, select").forEach(function (el) {
                        if (el.tagName === "SELECT") el.selectedIndex = 0;
                        else el.value = "";
                    });
                }
                updateSupplyDraftTotal();
            }
        });

        supplyRowsContainer.addEventListener("input", function (ev) {
            var target = ev.target;
            if (!target) return;
            var row = target.closest("tr.supply-item-row");
            if (!row) return;
            var rate = supplyForm ? parseFloat(supplyForm.getAttribute("data-usd-rate")) : NaN;
            var rubEl = row.querySelector(".supply-price-rub");
            var usdEl = row.querySelector(".supply-price-usd");

            if (target.classList.contains("supply-price-rub") && usdEl) {
                var rawRub = String(target.value).trim().replace(",", ".");
                if (rawRub === "") {
                    usdEl.value = "";
                } else {
                    var rubVal = parseFloat(rawRub);
                    if (!Number.isNaN(rubVal) && rubVal >= 0 && !Number.isNaN(rate) && rate > 0) {
                        usdEl.value = (rubVal / rate).toFixed(2);
                    }
                }
            } else if (target.classList.contains("supply-price-usd") && rubEl) {
                var rawUsd = String(target.value).trim().replace(",", ".");
                if (rawUsd === "") {
                    rubEl.value = "";
                } else {
                    var usdVal = parseFloat(rawUsd);
                    if (!Number.isNaN(usdVal) && usdVal >= 0 && !Number.isNaN(rate) && rate > 0) {
                        rubEl.value = (usdVal * rate).toFixed(2);
                    }
                }
            }
            updateSupplyDraftTotal();
        });

        updateSupplyDraftTotal();
    }

    // 4. Касса: отображение возраста/бонусов покупателя и доступности списания
    var customerSelect = document.getElementById("pos-customer-select");
    var ageHint = document.getElementById("pos-customer-age-hint");
    var redeemInput = document.getElementById("pos-redeem-points");
    var confirm18Box = document.getElementById("pos-confirm-18-wrap");

    function updatePosCustomerUi() {
        if (!customerSelect) return;
        var opt = customerSelect.options[customerSelect.selectedIndex];
        var ageAttr = opt ? opt.getAttribute("data-age") : "";
        var bonusAttr = opt ? opt.getAttribute("data-bonus") : "0";
        var hasCustomer = customerSelect.value !== "";

        if (redeemInput) {
            redeemInput.disabled = !hasCustomer;
            if (!hasCustomer) {
                redeemInput.value = "0";
            } else {
                redeemInput.max = bonusAttr || "0";
            }
        }

        if (ageHint) {
            if (!hasCustomer) {
                ageHint.textContent = "Анонимно: для алкоголя нужна отметка 18+.";
                ageHint.className = "muted";
            } else if (ageAttr !== "" && Number(ageAttr) < 18) {
                ageHint.textContent = "Покупателю " + ageAttr + " лет (<18 — алкоголь запрещён).";
                ageHint.className = "alert-inline danger";
            } else if (ageAttr !== "") {
                ageHint.textContent = "Возраст " + ageAttr + " лет (18+). Бонусов: " + bonusAttr + ".";
                ageHint.className = "muted";
            } else {
                ageHint.textContent = "Дата рождения не указана. Бонусов: " + bonusAttr + ".";
                ageHint.className = "muted";
            }
        }

        if (confirm18Box) {
            if (hasCustomer && ageAttr !== "" && Number(ageAttr) >= 18) {
                confirm18Box.style.opacity = "0.7";
            } else {
                confirm18Box.style.opacity = "1";
            }
        }
    }

    if (customerSelect) {
        customerSelect.addEventListener("change", updatePosCustomerUi);
        updatePosCustomerUi();
    }
});
