"""add key type to api keys

Adds ``api_keys.key_type`` ('run' | 'manage'). The column is NOT NULL with a server
default of 'run', so every key that already exists keeps its row, hash and
``is_active`` flag untouched and becomes a run-only key.

Generated with ``./makemigrations.sh``; trimmed to this one column — the unrelated
comment/server-default drift autogenerate reported on other tables is left out.

Revision ID: 65dbf0efce5d
Revises: e9b3c5d7f1a2
Create Date: 2026-12-31 17:27:23.588562

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '65dbf0efce5d'
down_revision = 'e9b3c5d7f1a2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('api_keys', schema=None) as batch_op:
        batch_op.add_column(sa.Column('key_type', sa.String(length=16), server_default='run', nullable=False, comment="What the key may do: 'run' (run-only) or 'manage' (full project API access)"))


def downgrade() -> None:
    with op.batch_alter_table('api_keys', schema=None) as batch_op:
        batch_op.drop_column('key_type')
