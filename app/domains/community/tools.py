"""Pure business logic functions for the community domain.

- register_update: records a new community update report.
- cast_vote: registers one vote per network and browser, then applies the consensus.
- apply_update / resolve_report: the organization's decision on a flagged report.
- get_entity_updates: retrieves existing updates for a campaign or animal ordered by vote count.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.animals.models import AnimalProfile
from app.domains.animals.tools import is_listed_animal
from app.domains.community.models import CommunityUpdate, CommunityVote
from app.domains.community.schemas import NOTE_MAX
from app.domains.sources.models import Source
from app.domains.sources.tools import is_public_source
from app.domains.sterilization.models import Campaign
from app.shared.ip_privacy import network_group, vote_key


async def _is_public(
    db: AsyncSession, model: type[Campaign] | type[AnimalProfile], entity_id: int
) -> bool:
    """True when the record and its organization are publicly visible."""
    query = (
        select(model.id)
        .join(Source, model.source_id == Source.id)
        .where(model.id == entity_id, is_public_source())
    )
    if model is AnimalProfile:
        query = query.where(is_listed_animal())
    result = await db.execute(query)
    return result.scalar_one_or_none() is not None


class DuplicateVoteError(Exception):
    """This network or browser already voted on the report."""


def _vote_rows(update_id: int, ip: str, cookie_id: str | None) -> list[CommunityVote]:
    voters = [("net", network_group(ip))]
    if cookie_id:
        voters.append(("cookie", f"cookie:{cookie_id}"))
    return [
        CommunityVote(
            update_id=update_id, kind=kind, voter_key=vote_key(update_id, voter)
        )
        for kind, voter in voters
    ]


async def voted_update_ids(
    db: AsyncSession, update_ids: list[int], ip: str, cookie_id: str | None
) -> list[int]:
    """The reports among `update_ids` that this voter already counted for."""
    keys = [
        row.voter_key
        for update_id in update_ids
        for row in _vote_rows(update_id, ip, cookie_id)
    ]
    result = await db.execute(
        select(CommunityVote.update_id)
        .where(CommunityVote.voter_key.in_(keys))
        .distinct()
    )
    return list(result.scalars().all())


async def register_update(
    db: AsyncSession,
    update_type: str,
    voter_ip: str,
    note: str | None = None,
    campaign_id: int | None = None,
    animal_id: int | None = None,
    cookie_id: str | None = None,
) -> CommunityUpdate:
    """Register a new community report; its author is the first voter."""

    if note is not None and len(note) > NOTE_MAX:
        raise ValueError(f"The comment is longer than {NOTE_MAX} characters")

    if campaign_id is not None:
        if not await _is_public(db, Campaign, campaign_id):
            raise ValueError(f"Campaign with id {campaign_id} does not exist")

    if animal_id is not None:
        if not await _is_public(db, AnimalProfile, animal_id):
            raise ValueError(f"Animal with id {animal_id} does not exist")

    note = (note or "").strip() or None
    new_update = CommunityUpdate(
        campaign_id=campaign_id,
        animal_id=animal_id,
        update_type=update_type,
        note=note,
        note_status="pending" if note else "none",
        votes=1,  # Report creator automatically contributes initial seed vote
    )

    db.add(new_update)
    await db.flush()
    db.add_all(_vote_rows(new_update.id, voter_ip, cookie_id))
    await db.commit()
    await db.refresh(new_update)
    return new_update


async def get_entity_updates(
    db: AsyncSession, campaign_id: int | None = None, animal_id: int | None = None
) -> list[CommunityUpdate]:
    """Retrieve community updates ordered by vote count and creation timestamp."""
    if campaign_id and not await _is_public(db, Campaign, campaign_id):
        return []
    if animal_id and not await _is_public(db, AnimalProfile, animal_id):
        return []

    query = select(CommunityUpdate)

    if campaign_id:
        query = query.where(CommunityUpdate.campaign_id == campaign_id)
    elif animal_id:
        query = query.where(CommunityUpdate.animal_id == animal_id)

    query = query.order_by(
        CommunityUpdate.votes.desc(), CommunityUpdate.created_at.desc()
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def cast_vote(
    db: AsyncSession, update_id: int, ip: str, cookie_id: str | None = None
) -> CommunityUpdate | None:
    """Cast a vote. At the threshold the report is flagged for its organization.

    Raises DuplicateVoteError when the network or the browser already voted.
    """
    # The row lock keeps concurrent votes from counting past each other
    result = await db.execute(
        select(CommunityUpdate).where(CommunityUpdate.id == update_id).with_for_update()
    )
    update_obj = result.scalar_one_or_none()

    if not update_obj:
        return None
    if update_obj.campaign_id and not await _is_public(
        db, Campaign, update_obj.campaign_id
    ):
        return None
    if update_obj.animal_id and not await _is_public(
        db, AnimalProfile, update_obj.animal_id
    ):
        return None
    update_obj.just_flagged = False
    if update_obj.status != "pending":
        return update_obj

    db.add_all(_vote_rows(update_id, ip, cookie_id))
    try:
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        raise DuplicateVoteError from error
    counted = await db.execute(
        select(func.count(CommunityVote.voter_key.distinct())).where(
            CommunityVote.update_id == update_id, CommunityVote.kind == "net"
        )
    )
    # Read cache for listing and ordering
    update_obj.votes = counted.scalar_one()

    # A vote never changes the reported record; its organization decides
    if update_obj.votes >= settings.COMMUNITY_VOTE_THRESHOLD:
        update_obj.status = "flagged"
        update_obj.flagged_at = datetime.now(UTC)
        update_obj.just_flagged = True

    await db.commit()
    await db.refresh(update_obj)
    return update_obj


async def apply_update(db: AsyncSession, update_obj: CommunityUpdate) -> bool:
    """Make the reported change official. The caller commits.

    False when the record stays as it was.
    """
    changed = False
    if update_obj.campaign_id:
        res_camp = await db.execute(
            select(Campaign).where(Campaign.id == update_obj.campaign_id)
        )
        camp = res_camp.scalar_one_or_none()
        if camp:
            if update_obj.update_type in ["full", "cancelled"]:
                if camp.status != update_obj.update_type:
                    camp.status = update_obj.update_type
                    changed = True
            elif update_obj.update_type == "confirmed":
                camp.last_confirmed_at = datetime.now(UTC)
                changed = True

    # --- Status resolution for animal profiles ---
    if update_obj.animal_id and update_obj.update_type in (
        "adopted",
        "in_treatment",
    ):
        res_animal = await db.execute(
            select(AnimalProfile).where(AnimalProfile.id == update_obj.animal_id)
        )
        animal = res_animal.scalar_one_or_none()
        # A report never brings back a retired or expired animal
        if (
            animal
            and animal.status not in ("inactive", "expired", update_obj.update_type)
            and (animal.status == "adopted" or animal.expires_at > datetime.now(UTC))
        ):
            if "adopted" in (animal.status, update_obj.update_type):
                animal.adopted_at = animal.adopted_at or datetime.now(UTC)
            animal.status = update_obj.update_type
            changed = True
    return changed


async def resolve_report(
    db: AsyncSession, update_id: int, accept: bool, status: str = "confirmed"
) -> bool:
    """Decide a flagged report once. False when it is no longer waiting."""
    result = await db.execute(
        select(CommunityUpdate)
        .where(CommunityUpdate.id == update_id, CommunityUpdate.status == "flagged")
        .with_for_update()
    )
    report = result.scalar_one_or_none()
    if report is None:
        return False
    if accept:
        report.changed = await apply_update(db, report)
    report.status = status if accept else "rejected"
    report.resolved_at = datetime.now(UTC)
    await db.commit()
    return True


# --- Moderation of visitor comments -------------------------------------------------


async def pending_comments(db: AsyncSession) -> list[CommunityUpdate]:
    """Comments waiting for the administrator, oldest first."""
    result = await db.execute(
        select(CommunityUpdate)
        .where(CommunityUpdate.note_status == "pending")
        .order_by(CommunityUpdate.created_at, CommunityUpdate.id)
    )
    return list(result.scalars().all())


async def count_pending_comments(db: AsyncSession) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(CommunityUpdate)
            .where(CommunityUpdate.note_status == "pending")
        )
    ) or 0


async def decide_comment(
    db: AsyncSession, update_id: int, approve: bool, reason: str | None = None
) -> bool:
    """Approve or reject a pending comment once. False when it is not waiting any more."""
    result = await db.execute(
        select(CommunityUpdate)
        .where(
            CommunityUpdate.id == update_id, CommunityUpdate.note_status == "pending"
        )
        .with_for_update()
    )
    report = result.scalar_one_or_none()
    if report is None:
        return False
    report.note_status = "approved" if approve else "rejected"
    report.note_reviewed_at = datetime.now(UTC)
    report.review_reason = (reason or "").strip()[:200] or None
    await db.commit()
    return True


async def discard_report(
    db: AsyncSession, update_id: int, reason: str | None = None
) -> bool:
    """Throw out a whole report (spam, attack): it stops counting and its comment is never shown.

    False when it was already decided.
    """
    result = await db.execute(
        select(CommunityUpdate)
        .where(
            CommunityUpdate.id == update_id,
            CommunityUpdate.status.in_(("pending", "flagged")),
        )
        .with_for_update()
    )
    report = result.scalar_one_or_none()
    if report is None:
        return False
    report.status = "rejected"
    report.resolved_at = datetime.now(UTC)
    if report.note_status == "pending":
        report.note_status = "rejected"
        report.note_reviewed_at = report.resolved_at
    report.review_reason = (reason or "").strip()[:200] or None
    await db.commit()
    return True


async def reports_for_source(
    db: AsyncSession, source_id: int, limit: int = 20
) -> list[dict[str, object]]:
    """The latest reports about one organization's records, for its panel.

    The visitor's text is included only once it is approved (and the report was not discarded).
    """
    animal_ids = select(AnimalProfile.id).where(AnimalProfile.source_id == source_id)
    campaign_ids = select(Campaign.id).where(Campaign.source_id == source_id)
    result = await db.execute(
        select(CommunityUpdate)
        .where(
            CommunityUpdate.animal_id.in_(animal_ids)
            | CommunityUpdate.campaign_id.in_(campaign_ids)
        )
        .order_by(CommunityUpdate.created_at.desc(), CommunityUpdate.id.desc())
        .limit(limit)
    )
    rows: list[dict[str, object]] = []
    for report in result.scalars().all():
        if report.animal_id is not None:
            record = await db.get(AnimalProfile, report.animal_id)
            name = record.name if record else ""
            kind = "animal"
        else:
            camp = await db.get(Campaign, report.campaign_id)
            name = camp.title if camp else ""
            kind = "jornada"
        shown = report.note_status == "approved" and report.status != "rejected"
        rows.append(
            {
                "kind": kind,
                "name": name,
                "update_type": report.update_type,
                "votes": report.votes,
                "status": report.status,
                "created_at": report.created_at,
                "note_status": report.note_status,
                "note": report.note if shown else None,
            }
        )
    return rows
