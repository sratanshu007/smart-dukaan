"""bakery_outbound_calling_fields

Revision ID: g2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-18 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "g2b3c4d5e6f7"
down_revision: Union[str, None] = "f1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call_sessions",
        sa.Column("customer_name", sa.String(length=160), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("customer_phone", sa.String(length=48), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("outbound_purpose", sa.String(length=80), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("outbound_context", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("outbound_opening_line", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("plivo_request_uuid", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "call_sessions",
        sa.Column("related_enquiry_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "call_sessions",
        sa.Column("related_callback_id", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("call_sessions", "related_callback_id")
    op.drop_column("call_sessions", "related_enquiry_id")
    op.drop_column("call_sessions", "plivo_request_uuid")
    op.drop_column("call_sessions", "outbound_opening_line")
    op.drop_column("call_sessions", "outbound_context")
    op.drop_column("call_sessions", "outbound_purpose")
    op.drop_column("call_sessions", "customer_phone")
    op.drop_column("call_sessions", "customer_name")
