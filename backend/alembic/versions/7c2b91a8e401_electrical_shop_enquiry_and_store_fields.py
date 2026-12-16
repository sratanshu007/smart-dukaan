"""electrical_shop_enquiry_and_store_fields

Revision ID: 7c2b91a8e401
Revises: 4034ea547fb9
Create Date: 2026-12-16 18:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '7c2b91a8e401'
down_revision: Union[str, None] = '4034ea547fb9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('store_settings', sa.Column('contact_number', sa.String(length=48), nullable=False, server_default=''))
    op.add_column('store_settings', sa.Column('official_whatsapp_number', sa.String(length=48), nullable=False, server_default=''))
    op.add_column('store_settings', sa.Column('brands_dealt_in', sa.Text(), nullable=False, server_default=''))
    op.add_column('store_settings', sa.Column('delivery_availability', sa.Text(), nullable=False, server_default=''))
    op.add_column('store_settings', sa.Column('payment_options', sa.Text(), nullable=False, server_default=''))
    op.add_column('store_settings', sa.Column('business_info', sa.Text(), nullable=False, server_default=''))

    op.add_column('customer_enquiries', sa.Column('whatsapp_number', sa.String(length=48), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('brand_preference', sa.String(length=160), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('quantity_text', sa.String(length=160), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('specifications', sa.Text(), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('project_application', sa.String(length=200), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('delivery_location', sa.String(length=200), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('additional_instructions', sa.Text(), nullable=False, server_default=''))
    op.add_column('customer_enquiries', sa.Column('whatsapp_summary_sent', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('customer_enquiries', sa.Column('customer_confirmed', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('customer_enquiries', sa.Column('follow_up_required', sa.Boolean(), nullable=False, server_default=sa.true()))

    op.add_column('notification_deliveries', sa.Column('recipient_type', sa.String(length=24), nullable=False, server_default='owner'))


def downgrade() -> None:
    op.drop_column('notification_deliveries', 'recipient_type')

    op.drop_column('customer_enquiries', 'follow_up_required')
    op.drop_column('customer_enquiries', 'customer_confirmed')
    op.drop_column('customer_enquiries', 'whatsapp_summary_sent')
    op.drop_column('customer_enquiries', 'additional_instructions')
    op.drop_column('customer_enquiries', 'delivery_location')
    op.drop_column('customer_enquiries', 'project_application')
    op.drop_column('customer_enquiries', 'specifications')
    op.drop_column('customer_enquiries', 'quantity_text')
    op.drop_column('customer_enquiries', 'brand_preference')
    op.drop_column('customer_enquiries', 'whatsapp_number')

    op.drop_column('store_settings', 'business_info')
    op.drop_column('store_settings', 'payment_options')
    op.drop_column('store_settings', 'delivery_availability')
    op.drop_column('store_settings', 'brands_dealt_in')
    op.drop_column('store_settings', 'official_whatsapp_number')
    op.drop_column('store_settings', 'contact_number')
