"""priya_distributor_calls_and_reports

Revision ID: h3c4d5e6f7a8
Revises: g2b3c4d5e6f7
Create Date: 2026-12-18 14:28:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h3c4d5e6f7a8"
down_revision: Union[str, None] = "g2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "distributors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("phone_number", sa.String(length=48), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("area", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("preferred_call_time", sa.String(length=64), nullable=False, server_default="09:30 AM"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_called_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_call_status", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("phone_number"),
    )
    op.create_index(op.f("ix_distributors_name"), "distributors", ["name"], unique=False)
    op.create_index(op.f("ix_distributors_phone_number"), "distributors", ["phone_number"], unique=True)
    op.create_index(op.f("ix_distributors_is_active"), "distributors", ["is_active"], unique=False)

    op.add_column("call_sessions", sa.Column("distributor_id", sa.Integer(), nullable=True))
    op.add_column(
        "call_sessions",
        sa.Column("distributor_city", sa.String(length=120), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("call_outcome_status", sa.String(length=32), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("callback_time", sa.String(length=120), nullable=False, server_default=""),
    )
    op.add_column(
        "call_sessions",
        sa.Column("questions_to_answer", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column("call_sessions", sa.Column("report_json", sa.JSON(), nullable=True))

    op.add_column("customer_enquiries", sa.Column("order_items_json", sa.JSON(), nullable=True))
    op.add_column(
        "customer_enquiries",
        sa.Column("questions_to_answer", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("callback_time", sa.String(length=120), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("customer_enquiries", "callback_time")
    op.drop_column("customer_enquiries", "questions_to_answer")
    op.drop_column("customer_enquiries", "order_items_json")

    op.drop_column("call_sessions", "report_json")
    op.drop_column("call_sessions", "questions_to_answer")
    op.drop_column("call_sessions", "callback_time")
    op.drop_column("call_sessions", "call_outcome_status")
    op.drop_column("call_sessions", "distributor_city")
    op.drop_column("call_sessions", "distributor_id")

    op.drop_index(op.f("ix_distributors_is_active"), table_name="distributors")
    op.drop_index(op.f("ix_distributors_phone_number"), table_name="distributors")
    op.drop_index(op.f("ix_distributors_name"), table_name="distributors")
    op.drop_table("distributors")
