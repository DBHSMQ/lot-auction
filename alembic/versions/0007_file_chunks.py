"""Куски файлов вместо одного bytea.

Старые файлы режутся по 4 МиБ. Байты не склеиваются в один объект дольше одного куска:
каждая строка читается отдельно, режется и сразу отпускается.

Revision ID: 0007_file_chunks
Revises: 0006_admin_folders
Create Date: 2026-12-09
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_file_chunks"
down_revision: Union[str, None] = "0006_admin_folders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHUNK_BYTES = 4 * 1024 * 1024


def _as_bytes(value: object) -> bytes:
    if value is None:
        return b""
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return bytes(value)


def upgrade() -> None:
    op.create_table(
        "admin_file_chunks",
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["admin_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id", "seq"),
    )
    bind = op.get_bind()
    file_ids = bind.execute(sa.text("SELECT id FROM admin_files ORDER BY id")).fetchall()
    for row in file_ids:
        file_id = row[0]
        blob = _as_bytes(bind.execute(sa.text("SELECT data FROM admin_files WHERE id = :id"), {"id": file_id}).scalar())
        offset = 0
        seq = 0
        length = len(blob)
        while offset < length:
            piece = blob[offset : offset + CHUNK_BYTES]
            bind.execute(
                sa.text("INSERT INTO admin_file_chunks (file_id, seq, data) VALUES (:file_id, :seq, :data)"),
                {"file_id": file_id, "seq": seq, "data": piece},
            )
            seq += 1
            offset += CHUNK_BYTES
            del piece
        del blob
    with op.batch_alter_table("admin_files") as batch:
        batch.drop_column("data")
    op.add_column("admin_files", sa.Column("ready", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("admin_files", sa.Column("received", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("admin_files", sa.Column("next_seq", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.add_column("admin_files", sa.Column("data", sa.LargeBinary(), nullable=True))
    bind = op.get_bind()
    file_ids = bind.execute(sa.text("SELECT id FROM admin_files ORDER BY id")).fetchall()
    for row in file_ids:
        file_id = row[0]
        parts = bind.execute(
            sa.text("SELECT data FROM admin_file_chunks WHERE file_id = :id ORDER BY seq"),
            {"id": file_id},
        ).fetchall()
        blob = bytearray()
        for part in parts:
            blob.extend(_as_bytes(part[0]))
        bind.execute(sa.text("UPDATE admin_files SET data = :data WHERE id = :id"), {"id": file_id, "data": bytes(blob)})
        del blob
    with op.batch_alter_table("admin_files") as batch:
        batch.drop_column("next_seq")
        batch.drop_column("received")
        batch.drop_column("ready")
    op.drop_table("admin_file_chunks")
