"""issue_change: the JIRA changelog, one row per changed field.

Feeds `tendril changes`. Nothing in the cache holds history before this
revision, so the table starts empty: a `tendril project sync KEY` fills it with
the newest histories JIRA embeds per issue (40 on the search endpoint), and
every later sync adds what changed since.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-01
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "issue_change",
        sa.Column("history_id", sa.String(), primary_key=True),
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("issue_key", sa.String(), nullable=False),
        sa.Column("author_account_id", sa.String(), nullable=True),
        sa.Column("created", sa.DateTime(), nullable=True),
        sa.Column("field", sa.String(), nullable=False),
        sa.Column("field_id", sa.String(), nullable=True),
        sa.Column("from_string", sa.Text(), nullable=True),
        sa.Column("to_string", sa.Text(), nullable=True),
    )
    op.create_index("ix_issue_change_created", "issue_change", ["created"])
    op.create_index("ix_issue_change_issue_key", "issue_change", ["issue_key"])


def downgrade() -> None:
    op.drop_index("ix_issue_change_issue_key", table_name="issue_change")
    op.drop_index("ix_issue_change_created", table_name="issue_change")
    op.drop_table("issue_change")
