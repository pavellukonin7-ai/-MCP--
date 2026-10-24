from __future__ import annotations

import importlib
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from mcp_server.commerce import CommerceRepository
from mcp_server.database import Database
from mcp_server.finance import FinanceRepository
from mcp_server.repository import ProductRepository


def make_repos(tmp_path: Path):
    db = Database(tmp_path / "v180.sqlite3")
    return ProductRepository(db), CommerceRepository(db), FinanceRepository(db)


def make_order(tmp_path: Path, *, order_no: str = "SO-FIN", qty: int = 2):
    products, commerce, finance = make_repos(tmp_path)
    products.create_product(
        sku="FIN-1", name="Finance Product", category="Finance",
        price=1000, purchase_price=600, initial_stock=10, min_stock=1,
    )
    commerce.create_sales_order(
        order_no=order_no, customer_name="ООО ФинКлиент",
        items=[{"sku": "FIN-1", "quantity": qty}],
    )
    return products, commerce, finance


def test_invoice_partial_and_full_payment(tmp_path: Path) -> None:
    _, _, finance = make_order(tmp_path)
    inv = finance.create_invoice(invoice_no="INV-1", order_no="SO-FIN", due_date="2099-12-31")
    assert inv["amount"] == 2000
    assert inv["paid"] == 0
    assert inv["outstanding"] == 2000
    assert inv["status"] == "issued"

    payment = finance.record_payment(
        payment_no="PAY-1", invoice_no="INV-1", amount=750,
        method="bank", reference="PP-001",
    )
    assert payment["amount"] == 750
    inv = finance.get_invoice("INV-1")
    assert inv["paid"] == 750
    assert inv["outstanding"] == 1250
    assert inv["status"] == "partially_paid"

    finance.record_payment(payment_no="PAY-2", invoice_no="INV-1", amount=1250, method="card")
    inv = finance.get_invoice("INV-1")
    assert inv["paid"] == 2000
    assert inv["outstanding"] == 0
    assert inv["status"] == "paid"
    assert inv["paid_at"]


def test_overpayment_duplicate_and_cancel_protection(tmp_path: Path) -> None:
    _, _, finance = make_order(tmp_path)
    finance.create_invoice(invoice_no="INV-2", order_no="SO-FIN")
    finance.record_payment(payment_no="PAY-10", invoice_no="INV-2", amount=500)
    with pytest.raises(ValueError, match="превышает задолженность"):
        finance.record_payment(payment_no="PAY-11", invoice_no="INV-2", amount=1600)
    with pytest.raises(ValueError, match="уже существует"):
        finance.record_payment(payment_no="PAY-10", invoice_no="INV-2", amount=100)
    with pytest.raises(ValueError, match="уже есть оплата"):
        finance.cancel_invoice("INV-2")


def test_one_invoice_per_order_and_cancel_unpaid(tmp_path: Path) -> None:
    _, _, finance = make_order(tmp_path)
    finance.create_invoice(invoice_no="INV-3", order_no="SO-FIN")
    with pytest.raises(ValueError, match="счёт уже создан"):
        finance.create_invoice(invoice_no="INV-OTHER", order_no="SO-FIN")
    cancelled = finance.cancel_invoice("INV-3")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(ValueError, match="отменённому"):
        finance.record_payment(payment_no="PAY-X", invoice_no="INV-3", amount=10)


def test_receivables_overdue_and_financial_summary(tmp_path: Path) -> None:
    products, commerce, finance = make_repos(tmp_path)
    products.create_product(
        sku="FIN-2", name="Finance 2", category="Finance",
        price=1500, purchase_price=900, initial_stock=10, min_stock=1,
    )
    commerce.create_sales_order(order_no="SO-A", customer_name="A", items=[{"sku":"FIN-2","quantity":2}])
    commerce.complete_sales_order("SO-A")
    commerce.create_sales_order(order_no="SO-B", customer_name="B", items=[{"sku":"FIN-2","quantity":1}])
    old_due = (date.today() - timedelta(days=1)).isoformat()
    finance.create_invoice(invoice_no="INV-A", order_no="SO-A", due_date=old_due)
    finance.create_invoice(invoice_no="INV-B", order_no="SO-B", due_date="2099-12-31")
    finance.record_payment(payment_no="PAY-A", invoice_no="INV-A", amount=1000)

    all_ar = finance.accounts_receivable()
    assert {x["invoice_no"] for x in all_ar} == {"INV-A", "INV-B"}
    overdue = finance.accounts_receivable(overdue_only=True)
    assert [x["invoice_no"] for x in overdue] == ["INV-A"]
    assert overdue[0]["outstanding"] == 2000

    summary = finance.financial_summary(days=30)
    assert summary["completed_sales_revenue"] == 3000
    assert summary["invoiced"] == 4500
    assert summary["collected"] == 1000
    assert summary["outstanding"] == 3500
    assert summary["overdue"] == 2000
    assert summary["open_invoices"] == 2
    assert summary["overdue_invoices"] == 1


def _web_client(tmp_path, monkeypatch):
    monkeypatch.setenv("PRODUCT_MCP_DB_PATH", str(tmp_path / "web-v180.sqlite3"))
    monkeypatch.setenv("WEB_ADMIN_PASSWORD", "admin-test-password")
    monkeypatch.setenv("WEB_API_KEY", "api-test-key")
    monkeypatch.setenv("WEB_SESSION_SECRET", "session-test-secret")
    monkeypatch.setenv("WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", "8099")
    sys.modules.pop("web_admin.app", None)
    module = importlib.import_module("web_admin.app")
    from starlette.testclient import TestClient
    return TestClient(module.app)


def test_web_api_invoice_payment_and_finance_page(tmp_path, monkeypatch) -> None:
    with _web_client(tmp_path, monkeypatch) as client:
        h = {"Authorization": "Bearer api-test-key", "X-ProductFlow-Client": "finance-test"}
        assert client.post("/api/v1/products", headers=h, json={
            "sku":"WF-1","name":"Web Finance","category":"Finance","price":2500,
            "purchase_price":1000,"initial_stock":10,"min_stock":1,
        }).status_code == 201
        assert client.post("/api/v1/sales", headers=h, json={
            "order_no":"WF-SO-1","customer_name":"Web Client",
            "items":[{"sku":"WF-1","quantity":2}],
        }).status_code == 201
        inv = client.post("/api/v1/invoices", headers=h, json={
            "invoice_no":"WF-INV-1","order_no":"WF-SO-1","due_date":"2099-12-31"
        })
        assert inv.status_code == 201
        assert inv.json()["amount"] == 5000
        pay = client.post("/api/v1/payments", headers=h, json={
            "payment_no":"WF-PAY-1","invoice_no":"WF-INV-1","amount":2000,"method":"bank"
        })
        assert pay.status_code == 201
        detail = client.get("/api/v1/invoices/WF-INV-1", headers=h)
        assert detail.json()["outstanding"] == 3000
        summary = client.get("/api/v1/finance/summary?days=30", headers=h)
        assert summary.status_code == 200
        assert summary.json()["collected"] == 2000
        ar = client.get("/api/v1/receivables", headers=h)
        assert ar.status_code == 200
        assert ar.json()[0]["invoice_no"] == "WF-INV-1"

        login = client.post("/login", data={"password":"admin-test-password","next":"/finance"}, follow_redirects=False)
        assert login.status_code == 303
        page = client.get("/finance")
        assert page.status_code == 200
        assert "Финансы" in page.text
        assert "WF-INV-1" in page.text
        assert "WF-PAY-1" in page.text
