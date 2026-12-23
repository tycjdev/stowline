"""Counts remember what the system had when a line was counted, credit lines point at the invoice line they credit,
payments can be voided

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # the new brand colour, for companies that never picked their own
    op.alter_column("app_settings", "brand_color", server_default=sa.text("'#2f5bea'"))
    op.execute("UPDATE app_settings SET brand_color = '#2f5bea' WHERE brand_color = '#0b6e8a'")
    op.add_column('stock_count_lines', sa.Column('system_qty', sa.Numeric(18, 4), nullable=True))
    op.add_column('invoice_lines', sa.Column('credit_line_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_invoice_lines_credit_line', 'invoice_lines', 'invoice_lines', ['credit_line_id'], ['id'])
    op.add_column('payments', sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payments', sa.Column('voided_by_id', sa.Integer(), nullable=True))
    op.add_column('payments', sa.Column('void_reason', sa.String(length=200), nullable=True))
    op.create_foreign_key('fk_payments_voided_by', 'payments', 'users', ['voided_by_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.alter_column("app_settings", "brand_color", server_default=sa.text("'#0b6e8a'"))
    op.drop_constraint('fk_payments_voided_by', 'payments', type_='foreignkey')
    op.drop_column('payments', 'void_reason')
    op.drop_column('payments', 'voided_by_id')
    op.drop_column('payments', 'voided_at')
    op.drop_constraint('fk_invoice_lines_credit_line', 'invoice_lines', type_='foreignkey')
    op.drop_column('invoice_lines', 'credit_line_id')
    op.drop_column('stock_count_lines', 'system_qty')
