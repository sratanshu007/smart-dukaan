"""diffic_digital_lead_and_call_fields

Revision ID: 9e4a12c3f8b0
Revises: 7c2b91a8e401
Create Date: 2026-12-17 18:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9e4a12c3f8b0"
down_revision: Union[str, None] = "7c2b91a8e401"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call_sessions",
        sa.Column(
            "call_classification",
            sa.String(length=48),
            nullable=False,
            server_default="genuine_inquiry",
        ),
    )
    op.add_column(
        "call_sessions",
        sa.Column("ended_by_ai", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "call_sessions",
        sa.Column("end_call_reason", sa.String(length=200), nullable=True),
    )

    op.add_column(
        "customer_enquiries",
        sa.Column("alternate_phone", sa.String(length=48), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("email", sa.String(length=160), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column(
            "requirement_type",
            sa.String(length=48),
            nullable=False,
            server_default="Application",
        ),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("platform_target", sa.String(length=160), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("business_problem", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("expected_solution", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("important_features", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("current_workflow_tools", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column("customer_message", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_enquiries",
        sa.Column(
            "lead_category",
            sa.String(length=32),
            nullable=False,
            server_default="business_lead",
        ),
    )


def downgrade() -> None:
    op.drop_column("customer_enquiries", "lead_category")
    op.drop_column("customer_enquiries", "customer_message")
    op.drop_column("customer_enquiries", "current_workflow_tools")
    op.drop_column("customer_enquiries", "important_features")
    op.drop_column("customer_enquiries", "expected_solution")
    op.drop_column("customer_enquiries", "business_problem")
    op.drop_column("customer_enquiries", "platform_target")
    op.drop_column("customer_enquiries", "requirement_type")
    op.drop_column("customer_enquiries", "email")
    op.drop_column("customer_enquiries", "alternate_phone")

    op.drop_column("call_sessions", "end_call_reason")
    op.drop_column("call_sessions", "ended_by_ai")
    op.drop_column("call_sessions", "call_classification")
