"""Папки хранилища администратора. Старые файлы остаются в корне.

Revision ID: 0006_admin_folders
Revises: 0005_admin_files
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_admin_folders"
down_revision: Union[str, None] = "0005_admin_files"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "admin_folders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["parent_id"], ["admin_folders.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_admin_folders_parent_id", "admin_folders", ["parent_id"])
    # NULL в folder_id — корень. Уже загруженные файлы остаются там.
    op.add_column("admin_files", sa.Column("folder_id", sa.Integer(), nullable=True))
    op.create_index("ix_admin_files_folder_id", "admin_files", ["folder_id"])
    if op.get_bind().dialect.name != "sqlite":
        op.create_foreign_key(
            "fk_admin_files_folder_id",
            "admin_files",
            "admin_folders",
            ["folder_id"],
            ["id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint("fk_admin_files_folder_id", "admin_files", type_="foreignkey")
    op.drop_index("ix_admin_files_folder_id", table_name="admin_files")
    op.drop_column("admin_files", "folder_id")
    op.drop_index("ix_admin_folders_parent_id", table_name="admin_folders")
    op.drop_table("admin_folders")
