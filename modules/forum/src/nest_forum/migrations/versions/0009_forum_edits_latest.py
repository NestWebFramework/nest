"""forum: an edited post is its topic's latest activity (the edits made before this version too)

Revision ID: forum_0009
Revises: forum_0008
Created: 2026-12-22 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0009"
down_revision: str | Sequence[str] | None = "forum_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    db = op.get_bind()
    topic = sa.table("forum_topic", sa.column("id", sa.Integer), sa.column("last_post_at", sa.DateTime), sa.column("last_author_id", sa.Integer))
    post = sa.table("forum_post", sa.column("id", sa.Integer), sa.column("topic_id", sa.Integer), sa.column("author_id", sa.Integer),
                    sa.column("edited_at", sa.DateTime), sa.column("hidden", sa.Boolean))
    rows = db.execute(
        sa.select(post.c.topic_id, post.c.author_id, post.c.edited_at)
        .join_from(post, topic, topic.c.id == post.c.topic_id)
        .where(post.c.edited_at.is_not(None), post.c.hidden.is_(False), post.c.edited_at > topic.c.last_post_at)
        .order_by(post.c.edited_at, post.c.id)
    ).all()
    for tid, author, at in {r[0]: r for r in rows}.values():  # each topic's newest edit
        db.execute(topic.update().where(topic.c.id == tid).values(last_post_at=at, last_author_id=author))


def downgrade() -> None:
    pass  # the times of the last replies are in the posts; nothing was lost
