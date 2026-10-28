"""projects and categories replace workspaces

Revision ID: a7c3e9f1b5d2
Revises: c9e3a7b5d1f8
Create Date: 2026-10-15 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'a7c3e9f1b5d2'
down_revision: Union[str, Sequence[str], None] = 'c9e3a7b5d1f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE entity_edge DROP CONSTRAINT entity_edge_owner_episode_name_fkey")
    op.execute(
        """
        ALTER TABLE entity_edge ADD CONSTRAINT entity_edge_owner_episode_name_fkey
        FOREIGN KEY (owner, episode_name) REFERENCES memory(owner, name)
        ON UPDATE CASCADE ON DELETE CASCADE
        """
    )

    op.execute("ALTER TABLE memory ADD COLUMN project TEXT NOT NULL DEFAULT ''")
    op.execute(
        """
        UPDATE memory m SET name = m.name || '-' || split_part(m.owner, ':', 2)
        WHERE split_part(m.owner, ':', 2) <> 'default'
          AND EXISTS (
            SELECT 1 FROM memory o
            WHERE split_part(o.owner, ':', 1) = split_part(m.owner, ':', 1)
              AND o.owner <> m.owner AND o.name = m.name
          )
        """
    )
    op.execute(
        """
        UPDATE memory SET
            project = CASE WHEN split_part(owner, ':', 2) IN ('', 'default') THEN ''
                           ELSE split_part(owner, ':', 2) END,
            owner = split_part(owner, ':', 1)
        """
    )

    op.execute("ALTER TABLE memory RENAME COLUMN type TO category")
    op.execute(
        """
        UPDATE memory SET category = CASE lower(category)
            WHEN 'guideline' THEN 'rule'
            WHEN 'rule' THEN 'rule'
            WHEN 'preference' THEN 'preference'
            WHEN 'environment' THEN 'environment'
            WHEN 'reference' THEN 'reference'
            WHEN 'user' THEN 'person'
            WHEN 'person' THEN 'person'
            WHEN 'decision' THEN 'decision'
            WHEN 'howto' THEN 'howto'
            WHEN 'incident' THEN 'incident'
            ELSE 'fact' END
        """
    )
    op.execute(
        "CREATE INDEX memory_owner_project_idx ON memory (owner, project) WHERE archived_at IS NULL"
    )

    op.execute("UPDATE entity_node SET owner = split_part(owner, ':', 1)")
    op.execute(
        """
        CREATE TEMP TABLE node_merge ON COMMIT DROP AS
        SELECT n.id AS old_id, k.keep_id
        FROM entity_node n
        JOIN (SELECT owner, name_norm, min(id) AS keep_id FROM entity_node GROUP BY owner, name_norm) k
          ON k.owner = n.owner AND k.name_norm = n.name_norm
        WHERE n.id <> k.keep_id
        """
    )
    op.execute("UPDATE entity_edge e SET source_id = m.keep_id FROM node_merge m WHERE e.source_id = m.old_id")
    op.execute("UPDATE entity_edge e SET target_id = m.keep_id FROM node_merge m WHERE e.target_id = m.old_id")
    op.execute("DELETE FROM entity_node n USING node_merge m WHERE n.id = m.old_id")

    op.execute(
        """
        CREATE TABLE project (
            owner      TEXT        NOT NULL,
            slug       TEXT        NOT NULL,
            remotes    TEXT[]      NOT NULL DEFAULT '{}',
            paths      TEXT[]      NOT NULL DEFAULT '{}',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (owner, slug)
        )
        """
    )
    op.execute("CREATE INDEX project_remotes_idx ON project USING gin (remotes)")
    op.execute(
        """
        INSERT INTO project (owner, slug)
        SELECT DISTINCT owner, project FROM memory WHERE project <> ''
        """
    )

    op.execute("UPDATE requests SET owner = split_part(owner, ':', 1) WHERE owner LIKE '%:%'")
    op.execute("DROP TABLE IF EXISTS session_candidate")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS project")
    op.execute("DROP INDEX IF EXISTS memory_owner_project_idx")
    op.execute("ALTER TABLE memory RENAME COLUMN category TO type")
    op.execute("UPDATE entity_node SET owner = owner || ':' || 'default'")
    op.execute(
        """
        UPDATE memory SET owner = owner || ':' || CASE WHEN project = '' THEN 'default' ELSE project END
        """
    )
    op.execute("ALTER TABLE memory DROP COLUMN project")
