"""Телефон, контактный email и аватар пользователя.

Revision ID: 0004_profile
Revises: 0003_messages
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_profile"
down_revision: Union[str, None] = "0003_messages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(length=16), nullable=True))
    op.add_column("users", sa.Column("contact_email", sa.String(length=254), nullable=True))
    op.add_column("users", sa.Column("avatar_content_type", sa.String(length=40), nullable=True))
    op.add_column("users", sa.Column("avatar_bytes", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "avatar_bytes")
    op.drop_column("users", "avatar_content_type")
    op.drop_column("users", "contact_email")
    op.drop_column("users", "phone")
