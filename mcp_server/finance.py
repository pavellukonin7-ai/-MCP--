from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mcp_server.database import Database
from mcp_server.repository import minor_to_price, price_to_minor, utc_now


INVOICE_STATUSES = {"issued", "partially_paid", "paid", "overdue", "cancelled"}
PAYMENT_METHODS = {"bank", "cash", "card", "online", "other"}


class FinanceRepository:
    """Invoices, incoming payments, receivables and cash-collection analytics."""

    def __init__(self, database: Database) -> None:
        self.db = database

    @staticmethod
    def _validate_due_date(value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        raw = str(value).strip()
        try:
            date.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError("Срок оплаты должен быть в формате YYYY-MM-DD") from exc
        return raw

    @staticmethod
    def _effective_status(row: Any) -> str:
        stored = str(row["status"])
        if stored == "cancelled":
            return stored
        amount = int(row["amount_minor"])
        paid = int(row["paid_minor"])
        if paid >= amount:
            return "paid"
        due_date = row["due_date"]
        if due_date and str(due_date) < date.today().isoformat():
            return "overdue"
        if paid > 0:
            return "partially_paid"
        return "issued"

    def _invoice_dict(self, row: Any) -> dict[str, Any]:
        amount_minor = int(row["amount_minor"])
        paid_minor = int(row["paid_minor"])
        outstanding_minor = max(0, amount_minor - paid_minor)
        return {
            "id": int(row["id"]),
            "invoice_no": str(row["invoice_no"]),
            "order_no": str(row["order_no"]),
            "customer_code": str(row["customer_code"] or ""),
            "customer_name": str(row["customer_name"] or ""),
            "amount": minor_to_price(amount_minor),
            "paid": minor_to_price(paid_minor),
            "outstanding": minor_to_price(outstanding_minor),
            "status": self._effective_status(row),
            "due_date": row["due_date"],
            "issued_at": str(row["issued_at"]),
            "paid_at": row["paid_at"],
            "comment": str(row["comment"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_invoice(
        self,
        *,
        invoice_no: str,
        order_no: str,
        due_date: str | None = None,
        comment: str = "",
    ) -> dict[str, Any]:
        invoice_no = invoice_no.strip().upper()
        order_no = order_no.strip().upper()
        if not invoice_no:
            raise ValueError("Номер счёта обязателен")
        if not order_no:
            raise ValueError("Номер заказа обязателен")
        due = self._validate_due_date(due_date)
        now = utc_now()
        with self.db.transaction() as connection:
            order = connection.execute(
                """
                SELECT so.id, so.order_no, so.status, so.revenue_minor, so.customer_id, so.customer_name
                FROM sales_orders so WHERE so.order_no = ? COLLATE NOCASE
                """,
                (order_no,),
            ).fetchone()
            if order is None:
                raise ValueError(f"Заказ {order_no} не найден")
            if str(order["status"]) == "cancelled":
                raise ValueError("Нельзя выставить счёт по отменённому заказу")
            amount_minor = int(order["revenue_minor"])
            if amount_minor <= 0:
                raise ValueError("Сумма заказа должна быть больше нуля")
            try:
                connection.execute(
                    """
                    INSERT INTO invoices(
                        invoice_no, sales_order_id, customer_id, amount_minor, paid_minor,
                        status, due_date, issued_at, paid_at, comment, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 0, 'issued', ?, ?, NULL, ?, ?, ?)
                    """,
                    (
                        invoice_no,
                        int(order["id"]),
                        order["customer_id"],
                        amount_minor,
                        due,
                        now,
                        comment.strip(),
                        now,
                        now,
                    ),
                )
            except Exception as exc:
                text = str(exc).upper()
                if "INVOICES.INVOICE_NO" in text or "UNIQUE" in text and invoice_no in str(exc):
                    raise ValueError(f"Счёт {invoice_no} уже существует") from exc
                if "INVOICES.SALES_ORDER_ID" in text or "UNIQUE" in text:
                    raise ValueError(f"Для заказа {order_no} счёт уже создан") from exc
                raise
        return self.get_invoice(invoice_no)

    def get_invoice(self, invoice_no: str) -> dict[str, Any]:
        invoice_no = invoice_no.strip().upper()
        with self.db.connect() as connection:
            row = connection.execute(
                """
                SELECT i.*, so.order_no, so.customer_name,
                       COALESCE(c.code, '') AS customer_code
                FROM invoices i
                JOIN sales_orders so ON so.id = i.sales_order_id
                LEFT JOIN customers c ON c.id = i.customer_id
                WHERE i.invoice_no = ? COLLATE NOCASE
                """,
                (invoice_no,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Счёт {invoice_no} не найден")
        return self._invoice_dict(row)

    def list_invoices(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if status is not None:
            status = status.strip().lower()
            if status and status not in INVOICE_STATUSES:
                raise ValueError(f"Неизвестный статус счёта: {status}")
        limit = max(1, min(int(limit), 1000))
        with self.db.connect() as connection:
            rows = connection.execute(
                """
                SELECT i.*, so.order_no, so.customer_name,
                       COALESCE(c.code, '') AS customer_code
                FROM invoices i
                JOIN sales_orders so ON so.id = i.sales_order_id
                LEFT JOIN customers c ON c.id = i.customer_id
                ORDER BY i.id DESC LIMIT ?
                """,
                (max(limit * 4, limit),),
            ).fetchall()
        items = [self._invoice_dict(row) for row in rows]
        if status:
            items = [item for item in items if item["status"] == status]
        return items[:limit]

    def cancel_invoice(self, invoice_no: str) -> dict[str, Any]:
        invoice_no = invoice_no.strip().upper()
        now = utc_now()
        with self.db.transaction() as connection:
            row = connection.execute(
                "SELECT id, status, paid_minor FROM invoices WHERE invoice_no = ? COLLATE NOCASE",
                (invoice_no,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Счёт {invoice_no} не найден")
            if str(row["status"]) == "cancelled":
                return self.get_invoice(invoice_no)
            if int(row["paid_minor"]) > 0:
                raise ValueError("Нельзя отменить счёт, по которому уже есть оплата")
            connection.execute(
                "UPDATE invoices SET status='cancelled', updated_at=? WHERE id=?",
                (now, int(row["id"])),
            )
        return self.get_invoice(invoice_no)

    def record_payment(
        self,
        *,
        payment_no: str,
        invoice_no: str,
        amount: float | int | str,
        method: str = "bank",
        reference: str = "",
        comment: str = "",
        received_at: str | None = None,
    ) -> dict[str, Any]:
        payment_no = payment_no.strip().upper()
        invoice_no = invoice_no.strip().upper()
        if not payment_no:
            raise ValueError("Номер платежа обязателен")
        method = method.strip().lower() or "bank"
        if method not in PAYMENT_METHODS:
            raise ValueError(f"Неизвестный способ оплаты: {method}")
        amount_minor = price_to_minor(amount)
        if amount_minor <= 0:
            raise ValueError("Сумма платежа должна быть больше нуля")
        received = (received_at or utc_now()).strip()
        if received_at:
            try:
                datetime.fromisoformat(received.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("received_at должен быть ISO datetime") from exc
        now = utc_now()
        with self.db.transaction() as connection:
            invoice = connection.execute(
                """
                SELECT i.id, i.sales_order_id, i.customer_id, i.amount_minor, i.paid_minor, i.status
                FROM invoices i WHERE i.invoice_no = ? COLLATE NOCASE
                """,
                (invoice_no,),
            ).fetchone()
            if invoice is None:
                raise ValueError(f"Счёт {invoice_no} не найден")
            if str(invoice["status"]) == "cancelled":
                raise ValueError("Нельзя принять оплату по отменённому счёту")
            outstanding = int(invoice["amount_minor"]) - int(invoice["paid_minor"])
            if amount_minor > outstanding:
                raise ValueError(
                    f"Сумма платежа превышает задолженность: осталось {minor_to_price(outstanding):.2f} ₽"
                )
            try:
                connection.execute(
                    """
                    INSERT INTO payments(
                        payment_no, invoice_id, sales_order_id, customer_id, amount_minor,
                        method, reference, comment, received_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payment_no,
                        int(invoice["id"]),
                        int(invoice["sales_order_id"]),
                        invoice["customer_id"],
                        amount_minor,
                        method,
                        reference.strip(),
                        comment.strip(),
                        received,
                        now,
                    ),
                )
            except Exception as exc:
                if "UNIQUE" in str(exc).upper():
                    raise ValueError(f"Платёж {payment_no} уже существует") from exc
                raise
            new_paid = int(invoice["paid_minor"]) + amount_minor
            new_status = "paid" if new_paid >= int(invoice["amount_minor"]) else "partially_paid"
            paid_at = received if new_status == "paid" else None
            connection.execute(
                """
                UPDATE invoices
                SET paid_minor=?, status=?, paid_at=COALESCE(?, paid_at), updated_at=?
                WHERE id=?
                """,
                (new_paid, new_status, paid_at, now, int(invoice["id"])),
            )
        return self.get_payment(payment_no)

    def get_payment(self, payment_no: str) -> dict[str, Any]:
        payment_no = payment_no.strip().upper()
        with self.db.connect() as connection:
            row = connection.execute(
                """
                SELECT p.*, i.invoice_no, so.order_no, so.customer_name,
                       COALESCE(c.code, '') AS customer_code
                FROM payments p
                JOIN invoices i ON i.id=p.invoice_id
                JOIN sales_orders so ON so.id=p.sales_order_id
                LEFT JOIN customers c ON c.id=p.customer_id
                WHERE p.payment_no=? COLLATE NOCASE
                """,
                (payment_no,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Платёж {payment_no} не найден")
        return {
            "id": int(row["id"]),
            "payment_no": str(row["payment_no"]),
            "invoice_no": str(row["invoice_no"]),
            "order_no": str(row["order_no"]),
            "customer_code": str(row["customer_code"] or ""),
            "customer_name": str(row["customer_name"] or ""),
            "amount": minor_to_price(int(row["amount_minor"])),
            "method": str(row["method"]),
            "reference": str(row["reference"] or ""),
            "comment": str(row["comment"] or ""),
            "received_at": str(row["received_at"]),
            "created_at": str(row["created_at"]),
        }

    def list_payments(self, *, days: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 1000))
        params: list[Any] = []
        where = ""
        if days is not None:
            days = max(1, min(int(days), 3650))
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()
            where = "WHERE p.received_at >= ?"
            params.append(cutoff)
        params.append(limit)
        with self.db.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT p.payment_no
                FROM payments p {where}
                ORDER BY p.received_at DESC, p.id DESC LIMIT ?
                """,
                params,
            ).fetchall()
        return [self.get_payment(str(row["payment_no"])) for row in rows]

    def accounts_receivable(self, *, overdue_only: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        invoices = self.list_invoices(limit=max(limit * 4, 200))
        result = [x for x in invoices if x["status"] != "cancelled" and x["outstanding"] > 0]
        if overdue_only:
            result = [x for x in result if x["status"] == "overdue"]
        result.sort(key=lambda x: ((x["due_date"] or "9999-12-31"), x["invoice_no"]))
        return result[: max(1, min(int(limit), 1000))]

    def financial_summary(self, *, days: int = 30) -> dict[str, Any]:
        days = max(1, min(int(days), 3650))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()
        with self.db.connect() as connection:
            invoiced_minor = int(connection.execute(
                "SELECT COALESCE(SUM(amount_minor),0) FROM invoices WHERE status <> 'cancelled' AND issued_at >= ?",
                (cutoff,),
            ).fetchone()[0] or 0)
            collected_minor = int(connection.execute(
                "SELECT COALESCE(SUM(amount_minor),0) FROM payments WHERE received_at >= ?",
                (cutoff,),
            ).fetchone()[0] or 0)
            sales_minor = int(connection.execute(
                "SELECT COALESCE(SUM(revenue_minor),0) FROM sales_orders WHERE status='completed' AND completed_at >= ?",
                (cutoff,),
            ).fetchone()[0] or 0)
            payments_count = int(connection.execute(
                "SELECT COUNT(*) FROM payments WHERE received_at >= ?",
                (cutoff,),
            ).fetchone()[0] or 0)
            invoices_count = int(connection.execute(
                "SELECT COUNT(*) FROM invoices WHERE status <> 'cancelled' AND issued_at >= ?",
                (cutoff,),
            ).fetchone()[0] or 0)
        receivable = self.accounts_receivable(limit=1000)
        overdue = [x for x in receivable if x["status"] == "overdue"]
        outstanding = round(sum(float(x["outstanding"]) for x in receivable), 2)
        overdue_total = round(sum(float(x["outstanding"]) for x in overdue), 2)
        invoiced = minor_to_price(invoiced_minor)
        collected = minor_to_price(collected_minor)
        return {
            "days": days,
            "completed_sales_revenue": minor_to_price(sales_minor),
            "invoiced": invoiced,
            "collected": collected,
            "outstanding": outstanding,
            "overdue": overdue_total,
            "invoices_count": invoices_count,
            "payments_count": payments_count,
            "open_invoices": len(receivable),
            "overdue_invoices": len(overdue),
            "collection_rate": round((collected / invoiced * 100), 2) if invoiced > 0 else 0.0,
            "top_receivables": receivable[:10],
        }
