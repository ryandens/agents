"""Record queued writes atomically with their database changes."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE write_operation_receipts (
            id UUID PRIMARY KEY,
            status INTEGER NOT NULL,
            result JSONB NOT NULL,
            fingerprint TEXT NOT NULL
        )
    """)


def downgrade():
    op.execute("DROP TABLE write_operation_receipts")
