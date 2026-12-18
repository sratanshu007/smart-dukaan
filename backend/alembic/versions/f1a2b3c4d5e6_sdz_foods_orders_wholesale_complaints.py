"""sdz_foods_orders_wholesale_complaints

Revision ID: f1a2b3c4d5e6
Revises: 9e4a12c3f8b0
Create Date: 2026-12-18 13:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, None] = "9e4a12c3f8b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "customer_enquiries",
        sa.Column("order_purpose", sa.String(length=32), nullable=False, server_default="personal"),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("business_name", sa.String(length=160), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("delivery_city", sa.String(length=100), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("delivery_state", sa.String(length=100), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("delivery_pincode", sa.String(length=16), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("unit_price_inr", sa.Numeric(precision=10, scale=2), nullable=True),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("estimated_total_inr", sa.Numeric(precision=12, scale=2), nullable=True),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("complaint_details", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("order_reference", sa.String(length=80), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("customer_enquiries", "order_reference")
    op.drop_column("customer_enquiries", "complaint_details")
    op.drop_column("customer_enquiries", "estimated_total_inr")
    op.drop_column("customer_enquiries", "unit_price_inr")
    op.drop_column("customer_enquiries", "delivery_pincode")
    op.drop_column("customer_enquiries", "delivery_state")
    op.drop_column("customer_enquiries", "delivery_city")
    op.drop_column("customer_enquiries", "business_name")
    op.drop_column("customer_enquiries", "order_purpose")
