# ProductFlow AI v1.8.0 — обновление с v1.7.0

v1.8.0 добавляет финансовый контур поверх существующих заказов: счета, входящие платежи, дебиторскую задолженность, просрочку и финансовую сводку.

## Безопасное обновление

```bash
rm -rf /root/productflow-v1.8.0-stage
mkdir -p /root/productflow-v1.8.0-stage
python3 -m zipfile -e /root/ProductFlow_AI_product-mcp_v1.8.0.zip /root/productflow-v1.8.0-stage

bash -n /root/productflow-v1.8.0-stage/product-mcp/deploy/update_server.sh
bash /root/productflow-v1.8.0-stage/product-mcp/deploy/update_server.sh /opt/productflow-ai
```

Updater сохраняет `.env` и `data/`, останавливает оба systemd-сервиса, применяет совместимую SQLite-миграцию, устанавливает зависимости, запускает health-check, полный pytest, systemd и Web smoke-test.

## Контроль после обновления

```bash
cd /opt/productflow-ai
source .venv/bin/activate
python -m scripts.healthcheck
python -m scripts.smoke_test_mcp
python -m pytest -ra
curl -fsS http://127.0.0.1:8090/api/v1/health | python3 -m json.tool
systemctl is-active productflow-ai.service
systemctl is-active productflow-web.service
```

Ожидается MCP с 46 инструментами и полный успешный pytest.

## Новые SQLite-таблицы

- `invoices` — один счёт на заказ клиента;
- `payments` — входящие платежи по счетам.

Существующие товары, остатки, склады, клиенты, заказы, резервы и история не изменяются.
