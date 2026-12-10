"""Join the 1.2.4 production line (20260909_0032a) with the 1.3 RC line (20260924_0039).

Both heads descend from 20260909_0032. 0032a only creates the four creative CPU tables, which no
revision on the RC line touches, so this is a pure merge point: Alembic applies whichever parent a
database is missing and records both. A production database at 0032a runs 0033..0039 and then
this revision; a database built from the RC line runs 0032a once; a fresh install runs both.
"""

revision = "20261118_0040"
down_revision = ("20260924_0039", "20260909_0032a")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
