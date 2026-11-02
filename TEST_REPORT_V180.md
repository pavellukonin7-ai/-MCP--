# ProductFlow AI v1.8.0 — Test report

## Новые проверки финансового контура

1. Создание счёта по заказу на полную сумму заказа.
2. Один активный счёт на один заказ.
3. Частичная оплата переводит счёт в `partially_paid`.
4. Полная оплата переводит счёт в `paid` и обнуляет задолженность.
5. Просроченный неоплаченный или частично оплаченный счёт имеет эффективный статус `overdue`.
6. Переплата сверх остатка задолженности запрещена.
7. Повторный номер платежа запрещён.
8. Счёт с уже полученной оплатой нельзя отменить.
9. Неоплаченный счёт можно отменить; по отменённому счёту оплату принять нельзя.
10. Accounts receivable считает открытые и просроченные суммы.
11. Financial summary отдельно считает продажи, выставленные счета, полученные деньги, дебиторку и просрочку.
12. Web API покрывает создание счёта, платёж, карточку счёта, дебиторку и financial summary.
13. Web Admin `/finance` показывает счета и платежи из той же SQLite-базы.
14. Регрессия v1.2–v1.7 сохраняется.

В проекте 53 pytest-теста. На окружении без optional `openai`/`mcp` локально доступны 49; на production VPS updater запускает полный набор 53 тестов.


## Production verification — 24 October 2026

Обновление v1.7.0 → v1.8.0 проверено на production VPS после миграции существующей SQLite-базы.

Фактический health-check:

```text
Health OK: MCP=46 tools; products=5; units=49; warehouses=2; suppliers=2; sales_7d=25980.00; finance_tools=7
```

Полный regression suite на production:

```text
53 passed, 1 warning
```

Предупреждение относится к deprecated alias `anyio.abc.BlockingPortal` внутри Starlette TestClient и не влияет на runtime.

Проверено:

- `productflow-ai.service` — active / enabled;
- `productflow-web.service` — active / enabled;
- Web Admin / REST API слушает `127.0.0.1:8090`;
- `GET /api/v1/health` → 200 OK;
- `GET /api/v1/dashboard?days=30` → 200 OK;
- `GET /api/v1/finance/summary?days=30` → 200 OK;
- миграция создала таблицы `invoices` и `payments` без потери существующих данных;
- MCP содержит 46 tools, включая 7 финансовых инструментов.

### Live finance scenario

Реальный сценарий через Telegram также подтверждён:

1. `/finance 30` — продажи за период 25 980 ₽, дебиторка 0 ₽.
2. Создан счёт `INV-CRM-001` по заказу `CRM-SO-001`.
3. Сумма счёта: 14 000 ₽.
4. После выставления счёта дебиторка: 14 000 ₽.
5. Частичная оплата: 5 000 ₽.
6. Остаток задолженности: 9 000 ₽.
7. Статус счёта: `partially_paid`.
8. Financial summary и accounts receivable пересчитались корректно.

Таким образом подтверждён рабочий цикл:

```text
completed sale
→ invoice
→ accounts receivable
→ partial payment
→ remaining receivable
```
