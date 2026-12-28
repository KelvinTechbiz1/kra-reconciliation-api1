"""Add per-company comparison toggles to company_settings

Lets a company choose which checks decide a paired invoice's status: total base
amount, amount per VAT rate, KRA PIN, customer name and invoice date (within a number
of days). The CU number is always compared because it pairs the invoices. Existing
companies keep amount, VAT and PIN on; name and date start off.

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-28 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = 'company_settings'
_COLUMNS = [
    sa.Column('compare_amount', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('compare_vat', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('compare_pin', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('compare_partner_name', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column('compare_date', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column('date_tolerance_days', sa.Integer(), nullable=False, server_default='3'),
]


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table(_TABLE):
        return

    existing = {c['name'] for c in inspector.get_columns(_TABLE)}
    for column in _COLUMNS:
        if column.name not in existing:
            op.add_column(_TABLE, column)


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table(_TABLE):
        return

    existing = {c['name'] for c in inspector.get_columns(_TABLE)}
    for column in reversed(_COLUMNS):
        if column.name in existing:
            op.drop_column(_TABLE, column.name)
