"""add token version to users

Adds ``users.token_version``. The column is NOT NULL with a server default of 0,
so existing rows are untouched and access tokens issued before the column existed
(which carry no version and count as 0) keep working until the user changes their
password.

Generated with ``./makemigrations.sh``; trimmed to this one column — the unrelated
comment/server-default drift autogenerate reported on other tables is left out.

Revision ID: acb52b427ee8
Revises: 65dbf0efce5d
Create Date: 2026-12-31 23:21:24.195226

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'acb52b427ee8'
down_revision = '65dbf0efce5d'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('token_version', sa.Integer(), server_default='0', nullable=False, comment='Bumped on password change; access tokens carrying another value are rejected'))


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('token_version')
