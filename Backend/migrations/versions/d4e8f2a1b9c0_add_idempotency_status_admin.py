"""add idempotency key, shipment status column, and admin table

Revision ID: d4e8f2a1b9c0
Revises: ce9dc51cbdff
Create Date: 2026-12-19 16:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4e8f2a1b9c0'
down_revision: Union[str, Sequence[str], None] = 'ce9dc51cbdff'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


shipment_status_enum = sa.Enum(
    'placed',
    'in_transit',
    'out_for_delivery',
    'delivered',
    'cancelled',
    name='shipmentstatus',
)


def upgrade() -> None:
    bind = op.get_bind()
    shipment_status_enum.create(bind, checkfirst=True)

    op.add_column(
        'shipment',
        sa.Column(
            'status',
            shipment_status_enum,
            nullable=False,
            server_default='placed',
        ),
    )
    op.create_index('ix_shipment_status', 'shipment', ['status'], unique=False)

    op.add_column(
        'shipment',
        sa.Column('idempotency_key', sa.String(length=128), nullable=True),
    )
    op.create_index(
        'ix_shipment_idempotency_key',
        'shipment',
        ['idempotency_key'],
        unique=False,
    )
    op.create_unique_constraint(
        'uq_shipment_seller_idempotency_key',
        'shipment',
        ['seller_id', 'idempotency_key'],
    )

    op.create_table(
        'admin',
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('email', sa.String(), nullable=False),
        sa.Column('email_verified', sa.Boolean(), nullable=False),
        sa.Column('password_hash', sa.String(length=60), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    op.drop_table('admin')
    op.drop_constraint('uq_shipment_seller_idempotency_key', 'shipment', type_='unique')
    op.drop_index('ix_shipment_idempotency_key', table_name='shipment')
    op.drop_column('shipment', 'idempotency_key')
    op.drop_index('ix_shipment_status', table_name='shipment')
    op.drop_column('shipment', 'status')
