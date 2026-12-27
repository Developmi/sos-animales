"""SQLAlchemy model for CommunityUpdate.

- campaign_id / animal_id: exclusive foreign key to the reported entity (XOR constraint).
- update_type: str — 'confirmed' | 'full' | 'cancelled' | 'wrong_info' | 'adopted' | 'in_treatment'.
- votes: int — community consensus vote counter.
- created_at: timestamp.

The consensus voting threshold is configured via .env (COMMUNITY_VOTE_THRESHOLD, default 3-5).
"""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CommunityUpdate(Base):  # type: ignore[misc]
    __tablename__ = "community_updates"
    # Not stored: true on the instance returned by the vote that flagged it
    just_flagged = False
    # Not stored: whether resolving the report altered the reported record
    changed = False

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # XOR target: must reference a campaign OR an animal profile, never both
    campaign_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaigns.id"), nullable=True, index=True
    )
    animal_id: Mapped[int | None] = mapped_column(
        ForeignKey("animal_profiles.id"), nullable=True, index=True
    )

    # Update types: 'confirmed', 'full', 'cancelled', 'wrong_info', 'adopted', 'in_treatment'
    update_type: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # pending -> flagged -> confirmed | rejected | auto_applied
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    flagged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # The visitor's free text is published only after the administration approves it:
    # none (no text) -> pending -> approved | rejected. The report itself follows `status`.
    note_status: Mapped[str] = mapped_column(
        String(10), nullable=False, default="none", server_default="none"
    )
    note_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Internal reason for rejecting the comment or discarding the report; never shown
    review_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # When the administrator was told this comment is waiting (grouped notice)
    admin_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Community vote counter
    votes: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now()
    )

    # Database-level integrity constraint enforcing exclusive XOR targeting
    __table_args__ = (
        CheckConstraint(
            "(campaign_id IS NOT NULL AND animal_id IS NULL) OR "
            "(campaign_id IS NULL AND animal_id IS NOT NULL)",
            name="check_single_target",
        ),
    )


class CommunityVote(Base):  # type: ignore[misc]
    """One voter of one report, stored only as a keyed digest."""

    __tablename__ = "community_votes"
    __table_args__ = (
        UniqueConstraint("update_id", "voter_key", name="uq_community_vote_voter"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    update_id: Mapped[int] = mapped_column(
        ForeignKey("community_updates.id", ondelete="CASCADE"), nullable=False
    )
    voter_key: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(
        Enum(
            "net",
            "cookie",
            name="community_vote_kind",
            native_enum=False,
            create_constraint=True,
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
