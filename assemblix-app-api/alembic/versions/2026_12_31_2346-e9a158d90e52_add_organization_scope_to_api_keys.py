"""add organization scope to api keys

An API key now belongs either to one project (``project_id``) or to a whole
organization (``organization_id``): ``project_id`` becomes nullable and
``organization_id`` is added. Two check constraints keep the rows honest — exactly
one of the two owners is set, and an organization-wide key is always a ``run`` key.

Every key that already exists keeps its row, hash, project and ``is_active`` flag
untouched and stays a project key.

Generated with ``./makemigrations.sh``; trimmed to the ``api_keys`` changes — the
unrelated comment/server-default drift autogenerate reported on other tables is left
out. The check constraints (not detected by autogenerate) and the foreign key name
were filled in.

Revision ID: e9a158d90e52
Revises: acb52b427ee8
Create Date: 2026-12-31 23:46:48.941357

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'e9a158d90e52'
down_revision = 'acb52b427ee8'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('api_keys', schema=None) as batch_op:
        batch_op.add_column(sa.Column('organization_id', sa.Uuid(), nullable=True, comment='Set for an organization-wide run key; NULL for a project key'))
        batch_op.alter_column('project_id',
               existing_type=sa.UUID(),
               nullable=True)
        batch_op.create_index(batch_op.f('ix_api_keys_organization_id'), ['organization_id'], unique=False)
        batch_op.create_foreign_key('fk_api_keys_organization_id_organizations', 'organizations', ['organization_id'], ['id'], ondelete='CASCADE')
        batch_op.create_check_constraint('ck_api_keys_one_owner', '(project_id IS NULL) <> (organization_id IS NULL)')
        batch_op.create_check_constraint('ck_api_keys_organization_run_only', "organization_id IS NULL OR key_type = 'run'")


def downgrade() -> None:
    # Organization-wide keys have no project, so they cannot exist in the old shape.
    op.execute("DELETE FROM api_keys WHERE project_id IS NULL")
    with op.batch_alter_table('api_keys', schema=None) as batch_op:
        batch_op.drop_constraint('ck_api_keys_organization_run_only', type_='check')
        batch_op.drop_constraint('ck_api_keys_one_owner', type_='check')
        batch_op.drop_constraint('fk_api_keys_organization_id_organizations', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_api_keys_organization_id'))
        batch_op.alter_column('project_id',
               existing_type=sa.UUID(),
               nullable=False)
        batch_op.drop_column('organization_id')
