from typing import Sequence, Union

from alembic import op


revision: str = "b1d7e4a2c9f5"
down_revision: Union[str, Sequence[str], None] = "a7c3e9f1b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = (
    "job",
    "extraction_cache",
    "instruction",
    "note",
    "fact",
    "source",
    "attribute_alias",
    "attribute",
    "entity_alias",
    "entity",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE entity (
            id             BIGSERIAL   PRIMARY KEY,
            owner          TEXT        NOT NULL,
            name           TEXT        NOT NULL,
            name_norm      TEXT        NOT NULL,
            kind           TEXT        NOT NULL CHECK (kind IN
                           ('person','organization','project','machine','service','technology','network','place')),
            project        TEXT        NOT NULL DEFAULT '',
            summary        TEXT        NOT NULL DEFAULT '',
            card_embedding vector(384),
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (owner, name_norm)
        )
        """
    )
    op.execute("CREATE INDEX entity_name_trgm_idx ON entity USING gin (name_norm gin_trgm_ops)")
    op.execute("CREATE INDEX entity_card_idx ON entity USING hnsw (card_embedding vector_cosine_ops)")
    op.execute(
        """
        CREATE TABLE entity_alias (
            owner      TEXT   NOT NULL,
            alias_norm TEXT   NOT NULL,
            entity_id  BIGINT NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
            PRIMARY KEY (owner, alias_norm)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE attribute (
            owner       TEXT        NOT NULL,
            name        TEXT        NOT NULL,
            cardinality TEXT        NOT NULL CHECK (cardinality IN ('one','many')),
            value_type  TEXT        NOT NULL CHECK (value_type IN
                        ('entity','text','ip','port','url','path','date','number','bool','version')),
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (owner, name)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE attribute_alias (
            owner     TEXT NOT NULL,
            alias     TEXT NOT NULL,
            attribute TEXT NOT NULL,
            PRIMARY KEY (owner, alias),
            FOREIGN KEY (owner, attribute) REFERENCES attribute(owner, name) ON UPDATE CASCADE ON DELETE CASCADE
        )
        """
    )
    op.execute(
        """
        CREATE TABLE source (
            id         BIGSERIAL   PRIMARY KEY,
            owner      TEXT        NOT NULL,
            project    TEXT        NOT NULL DEFAULT '',
            kind       TEXT        NOT NULL CHECK (kind IN ('save','capture','replay','import')),
            text       TEXT        NOT NULL,
            text_hash  TEXT        NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (owner, text_hash)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE fact (
            id                BIGSERIAL   PRIMARY KEY,
            owner             TEXT        NOT NULL,
            entity_id         BIGINT      NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
            attribute         TEXT        NOT NULL,
            slot              TEXT        NOT NULL,
            value_text        TEXT,
            value_entity_id   BIGINT      REFERENCES entity(id) ON DELETE CASCADE,
            statement         TEXT        NOT NULL CHECK (length(statement) <= 300),
            quote             TEXT        NOT NULL,
            basis             TEXT        NOT NULL CHECK (basis IN ('stated','inferred')),
            source_id         BIGINT      REFERENCES source(id) ON DELETE SET NULL,
            embedding         vector(384),
            valid_from        TIMESTAMPTZ NOT NULL,
            valid_to          TIMESTAMPTZ,
            recorded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_confirmed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (num_nonnulls(value_text, value_entity_id) = 1),
            FOREIGN KEY (owner, attribute) REFERENCES attribute(owner, name) ON UPDATE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX fact_current_slot ON fact (owner, entity_id, attribute, slot) WHERE valid_to IS NULL"
    )
    op.execute("CREATE INDEX fact_value_entity_idx ON fact (value_entity_id) WHERE valid_to IS NULL")
    op.execute("CREATE INDEX fact_history_idx ON fact (owner, entity_id, attribute, slot, valid_from)")
    op.execute(
        """
        CREATE TABLE note (
            id         BIGSERIAL   PRIMARY KEY,
            owner      TEXT        NOT NULL,
            entity_id  BIGINT      NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
            title      TEXT        NOT NULL,
            title_norm TEXT        NOT NULL,
            body       TEXT        NOT NULL CHECK (length(body) <= 2000),
            source_id  BIGINT      REFERENCES source(id) ON DELETE SET NULL,
            embedding  vector(384),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (owner, entity_id, title_norm)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE instruction (
            owner      TEXT        NOT NULL,
            slug       TEXT        NOT NULL,
            project    TEXT        NOT NULL DEFAULT '',
            text       TEXT        NOT NULL CHECK (length(text) <= 600),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (owner, slug)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE extraction_cache (
            key            TEXT        PRIMARY KEY,
            owner          TEXT        NOT NULL,
            model          TEXT        NOT NULL,
            prompt_version TEXT        NOT NULL,
            response       JSONB       NOT NULL,
            tokens_in      INT         NOT NULL,
            tokens_out     INT         NOT NULL,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE job (
            id         BIGSERIAL   PRIMARY KEY,
            owner      TEXT        NOT NULL,
            kind       TEXT        NOT NULL CHECK (kind IN ('extract','replay')),
            payload    JSONB       NOT NULL,
            status     TEXT        NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
            attempts   INT         NOT NULL DEFAULT 0,
            run_after  TIMESTAMPTZ NOT NULL DEFAULT now(),
            error      TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX job_queue_idx ON job (run_after) WHERE status = 'queued'")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
