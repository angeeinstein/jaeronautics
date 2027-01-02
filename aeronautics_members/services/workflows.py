"""Operations that span more than one domain.

Each function here coordinates services that should not know about each other: a
welcome email needs both the mail machinery and the forum handoff; refreshing a
member's state touches billing, membership and the forum. Keeping the
coordination in its own module is what stops, say, the billing service from
importing the forum service and creating a cycle.

These are the natural entry points for a route -- HTML today, JSON later -- since
they express a complete operation rather than a step of one.
"""


import stripe
from flask import current_app
from flask_babel import _
from sqlalchemy import or_

from ..db_models import EmailDeliveryJob, ExternalWorkItem, Member, User, db
from . import ExternalServiceError
from ..mail_utils import send_mail
from ..notification_service import ADMIN_ERROR_CHANNEL
from ..security_utils import build_public_url
from .billing import (
    apply_runtime_stripe_config,
    get_latest_stripe_subscription_for_member,
    record_paid_invoices_missing_from_ledger,
    sync_member_subscription_state_from_subscription,
)
from ..forum_service import ForumProviderError
from .clock import get_now_utc
from .forum import (
    build_forum_entry_url,
    generate_suggested_username,
    get_forum_service,
    sync_member_forum_state,
)
from .forum_import import imported_email_for, old_forum_account_waiting
from .identity import is_others_confirmed_work_address, rotate_email_verification_nonce
from .membership import format_membership_date_display, sync_member_active_state
from .outbox import enqueue_forum_sync, pending_count, register_handler, try_now_for
from .notifications import (
    EMAIL_JOB_STATUS_CANCELED,
    EMAIL_JOB_STATUS_EXHAUSTED,
    EMAIL_JOB_STATUS_PENDING,
    EMAIL_JOB_STATUS_SENT,
    EMAIL_JOB_TYPE_WELCOME,
    WELCOME_EMAIL_RETRY_DELAYS,
    mark_email_delivery_jobs_sent,
    queue_curated_admin_notification,
    queue_welcome_email_retry_job,
)
from .settings import get_settings_map




def _display_date(value):
    return format_membership_date_display(value) if value is not None else None


def _teams_for_welcome():
    """The Teams page, for the welcome email -- only while teams are switched on."""
    from .teams import all_teams, team_labels, teams_enabled

    if not teams_enabled() or not all_teams(include_archived=False):
        return {"teams_url": None, "teams_label": None}
    return {"teams_url": build_public_url("teams.teams_home"), "teams_label": team_labels()[1]}


def send_member_welcome_email(app, member, force_send=False, notify_on_failure=True, queue_retry_on_failure=None, return_error=False):
    settings = get_settings_map()
    if queue_retry_on_failure is None:
        queue_retry_on_failure = not force_send

    if not force_send and settings.get("automatic_emails_enabled") != "True":
        return (False, _("Automatic welcome emails are disabled.")) if return_error else False

    from .mail_senders import account_for

    sender_account = account_for("welcome")
    template_name = settings.get("automatic_email_template")
    if not sender_account or not template_name:
        error_message = _("Email sender or template is not configured in the admin settings.")
        if force_send:
            raise ValueError(error_message)
        if queue_retry_on_failure:
            queue_welcome_email_retry_job(member, error_message=error_message)
        if notify_on_failure:
            queue_curated_admin_notification(
                ADMIN_ERROR_CHANNEL,
                "welcome_email_failed",
                _("A welcome email could not be sent because the sender or template is not configured."),
                payload={
                    "recipient": member.email_private,
                    "sender_account": sender_account or None,
                    "template_name": template_name or None,
                    "error": error_message,
                },
                target_user=member.user,
                target_member=member,
                commit=True,
            )
        return (False, error_message) if return_error else False

    suggested_username = member.user.forum_username if member.user and member.user.forum_username else generate_suggested_username(member)
    # Somebody whose university address an old forum account was registered
    # under gets that account -- and its username -- once they confirm the
    # address, which usually comes after this mail. So the new username would
    # be one they never use. Nor is the old one named: until the address is
    # confirmed, whoever typed it has not shown it is theirs, and naming the
    # account would tell them whose it is.
    reconnect_waiting = old_forum_account_waiting(member)

    forum_service = get_forum_service()
    forum_entry_url = None
    if forum_service.is_enabled() and member.user is not None:
        forum_entry_url = build_forum_entry_url(member.user, include_token=True)

    files = []
    from .. import legal_pdf

    if legal_pdf.attach_to_welcome_emails():
        files = legal_pdf.files_for_member(member)

    success, error_message = send_mail(
        from_account=sender_account,
        to_email=member.email_private,
        subject=_("Welcome to Joanneum Aeronautics!"),
        files=files or None,
        legal_texts_attached=[document["title"] for document in files],
        template_name=template_name,
        first_name=member.first_name,
        suggested_username=suggested_username,
        old_forum_account_waiting=reconnect_waiting,
        membership_ends_on_display=_display_date(member.membership_ends_on),
        renewal_due_on_display=_display_date(member.renewal_due_on),
        account_url=build_public_url("account.account"),
        forum_integration_enabled=forum_service.is_enabled(),
        forum_entry_url=forum_entry_url,
        **_teams_for_welcome(),
        now=get_now_utc(),
        return_error=True,
    )
    if success:
        mark_email_delivery_jobs_sent(EMAIL_JOB_TYPE_WELCOME, target_member=member)
        return (True, None) if return_error else True

    if queue_retry_on_failure:
        queue_welcome_email_retry_job(member, error_message=error_message)
    if notify_on_failure:
        queue_curated_admin_notification(
            ADMIN_ERROR_CHANNEL,
            "welcome_email_failed",
            _("A welcome email could not be sent."),
            payload={
                "recipient": member.email_private,
                "sender_account": sender_account,
                "template_name": template_name,
                "error": error_message,
            },
            target_user=member.user,
            target_member=member,
            commit=True,
        )
    return (False, error_message) if return_error else False


def refresh_member_billing_state(member, force_stripe_sync=False, sync_forum=False, on_date=None):
    if member is None:
        return False, None, None

    changed = False
    stripe_subscription = None
    references = (member.stripe_customer_id, member.stripe_subscription_id)
    has_stripe_reference = any(references)

    if has_stripe_reference and force_stripe_sync:
        stripe_subscription = get_latest_stripe_subscription_for_member(member)
        if stripe_subscription and sync_member_subscription_state_from_subscription(member, stripe_subscription):
            changed = True
        if stripe_subscription and record_paid_invoices_missing_from_ledger(member, stripe_subscription):
            changed = True
        # The lookup may have cleared a dead subscription or customer reference -- either one: the
        # subscription alone, with the customer kept, went uncommitted on a page that only commits a
        # change, and was looked up and cleared again on every view.
        if (member.stripe_customer_id, member.stripe_subscription_id) != references:
            changed = True

    if sync_member_active_state(member, on_date=on_date):
        changed = True

    forum_result = None
    forum_service = get_forum_service()
    if sync_forum and member.user is not None and (forum_service.is_enabled() or member.user.forum_account is not None):
        forum_result, _forum_service = sync_member_forum_state(member)
        if forum_result and forum_result.changed:
            changed = True

    return changed, stripe_subscription, forum_result


def sync_member_primary_email(member, new_email):
    new_email = (new_email or "").strip().lower()
    if not new_email:
        raise ValueError(_("The private email address is required."))

    existing_member = db.session.execute(
        db.select(Member).filter(Member.email_private == new_email, Member.id != member.id)
    ).scalar_one_or_none()
    if existing_member is not None or (
            new_email != (member.email_private or "").strip().lower()
            and is_others_confirmed_work_address(new_email, member)):
        # Also another member's confirmed university address, when it becomes the private one:
        # it signs in to their account. (An address kept as it was is not refused here.)
        raise ValueError(_("A membership profile with this email address already exists."))

    if member.user is not None:
        existing_user = db.session.execute(
            db.select(User).filter(User.email == new_email, User.id != member.user.id)
        ).scalar_one_or_none()
        if existing_user is not None:
            raise ValueError(_("An account with this email address already exists."))

    email_changed = member.email_private != new_email
    member.email_private = new_email

    if member.user is not None and member.user.email != new_email:
        member.user.email = new_email
        member.user.email_verified_at = None
        # Invalidate any verification/forum link issued for the previous address,
        # and any password-reset link sent there: whoever still reads the old
        # mailbox must not be able to take the account back through it.
        rotate_email_verification_nonce(member.user)
        member.user.password_reset_nonce = None
        # The login changed: sessions issued for the old one end.
        member.user.end_sessions()

    if email_changed and member.stripe_customer_id:
        try:
            apply_runtime_stripe_config()
            stripe.Customer.modify(member.stripe_customer_id, email=new_email)
        except Exception as exc:
            current_app.logger.warning(
                "Could not sync Stripe customer email for member_id=%s customer_id=%s: %s",
                member.id,
                member.stripe_customer_id,
                exc,
            )

    return email_changed


def process_email_delivery_jobs(app):
    now = get_now_utc()
    summary = {
        "processed": 0,
        "sent": 0,
        "exhausted": 0,
        "canceled": 0,
        "failed": 0,
    }
    jobs = db.session.execute(
        db.select(EmailDeliveryJob)
        .where(
            EmailDeliveryJob.status == EMAIL_JOB_STATUS_PENDING,
            or_(EmailDeliveryJob.next_attempt_at.is_(None), EmailDeliveryJob.next_attempt_at <= now),
        )
        .order_by(EmailDeliveryJob.next_attempt_at.asc(), EmailDeliveryJob.id.asc())
    ).scalars().all()
    if not jobs:
        return summary

    automatic_emails_enabled = get_settings_map().get("automatic_emails_enabled") == "True"

    for job in jobs:
        summary["processed"] += 1
        job.last_attempted_at = now

        if job.email_type != EMAIL_JOB_TYPE_WELCOME:
            job.status = EMAIL_JOB_STATUS_CANCELED
            job.next_attempt_at = None
            job.last_error = _("This queued email type is no longer supported.")
            summary["canceled"] += 1
            continue

        member = db.session.get(Member, job.target_member_id) if job.target_member_id else None
        if member is None:
            job.status = EMAIL_JOB_STATUS_CANCELED
            job.next_attempt_at = None
            job.last_error = _("The linked member profile no longer exists.")
            summary["canceled"] += 1
            continue

        job.recipient_email = member.email_private

        if not automatic_emails_enabled:
            job.status = EMAIL_JOB_STATUS_CANCELED
            job.next_attempt_at = None
            job.last_error = _("Automatic emails were disabled before this retry could be sent.")
            summary["canceled"] += 1
            continue

        success, error_message = send_member_welcome_email(
            app,
            member,
            force_send=False,
            notify_on_failure=False,
            queue_retry_on_failure=False,
            return_error=True,
        )
        if success:
            mark_email_delivery_jobs_sent(EMAIL_JOB_TYPE_WELCOME, target_member=member)
            job.status = EMAIL_JOB_STATUS_SENT
            job.sent_at = now
            job.next_attempt_at = None
            job.last_error = None
            summary["sent"] += 1
            continue

        summary["failed"] += 1
        job.last_error = (error_message or _("The welcome email could not be sent."))[:4000]
        job.retry_count += 1
        if job.retry_count >= len(WELCOME_EMAIL_RETRY_DELAYS):
            job.status = EMAIL_JOB_STATUS_EXHAUSTED
            job.next_attempt_at = None
            summary["exhausted"] += 1
            queue_curated_admin_notification(
                ADMIN_ERROR_CHANNEL,
                "welcome_email_retry_exhausted",
                _("A welcome email could not be delivered after automatic retries."),
                payload={
                    "recipient": member.email_private,
                    "last_error": job.last_error,
                    "retry_count": job.retry_count,
                },
                target_user=member.user,
                target_member=member,
                commit=False,
            )
            continue

        job.next_attempt_at = now + WELCOME_EMAIL_RETRY_DELAYS[job.retry_count]

    return summary


def _handle_forum_sync_work(item):
    """Outbox handler: bring one member's Discourse state up to date.

    Raises on a reported sync error so the item is retried with backoff rather
    than being marked done while the two systems still disagree.
    """
    member = item.member
    if member is None or member.user is None:
        # The member was deleted after the work was queued; nothing left to do.
        return
    if member.deleted_at is not None:
        # Erased between queueing and running. Syncing now would push the
        # placeholder profile to Discourse and undo the anonymisation.
        return
    # After a reconnect, the account left behind holds the address this sync
    # gives the kept one, and Discourse refuses it ("Primary email has already
    # been taken") until the leftover is dealt with. The queue runs the oldest
    # item first -- often this sync -- so the cleanup is done here, first.
    if not finish_forum_cleanup_for(member.user):
        raise ExternalServiceError(
            f"Forum sync for member_id={member.id} waits for the forum account a reconnection "
            "left behind to be removed."
        )
    result, _service = sync_member_forum_state(member)
    db.session.commit()
    if result is not None and result.error:
        raise ExternalServiceError(f"Forum sync failed for member_id={member.id}: {result.error}")


def _handle_forum_rename_work(item):
    """Outbox handler: give a forum account the name an administrator chose.

    Retried while the forum cannot be reached. A name the forum refuses --
    taken there by an account the portal does not know, an archived one from
    the old board say -- will be refused again, so that is not retried: the
    portal goes back to the name the forum has, and an administrator is told.
    """
    user = item.user
    if user is None or getattr(user, "deleted_at", None) is not None:
        return
    member = user.member
    if member is not None and member.deleted_at is not None:
        return
    wanted = user.forum_username
    renamed_to, error, lasting = get_forum_service().rename_user(user)
    if error and not lasting:
        db.session.commit()
        raise ExternalServiceError(f"Forum rename failed for user_id={user.id}: {error}")
    if error:
        current_name = (user.forum_account.last_synced_username if user.forum_account else None)
        current_app.logger.warning(
            "The forum refused to rename user_id=%s to %r: %s", user.id, wanted, error,
        )
        queue_curated_admin_notification(
            ADMIN_ERROR_CHANNEL,
            "forum_rename_refused",
            _("The forum refused a new username. The member keeps their old one."),
            payload={"wanted": wanted, "kept": current_name, "reason": error},
            target_user=user,
            target_member=member,
            commit=False,
        )
        if current_name:
            user.forum_username = current_name
        db.session.commit()
        return
    if renamed_to and renamed_to != user.forum_username:
        # The forum adjusted it (too long, say); the forum's is the real one.
        user.forum_username = renamed_to
    db.session.commit()


def _handle_forum_anonymise_work(item):
    """Outbox handler: retry a Discourse anonymisation an erasure could not do.

    The local data is already gone by the time this runs, so there is nothing to
    fall back to -- this has to keep trying until Discourse accepts it. Raising
    on failure is what puts it back in the queue with backoff.
    """
    user = item.user
    if user is None or user.forum_account is None:
        return
    anonymised, error = get_forum_service().anonymize_user(user)
    db.session.commit()
    if error:
        raise ExternalServiceError(f"Forum anonymisation failed for user_id={user.id}: {error}")
    if not anonymised:
        # No remote account to anonymise (already gone, or the integration is
        # switched off). Nothing further will change that, so stop retrying.
        current_app.logger.info(
            "No Discourse account to anonymise for user_id=%s; marking the work done.", user.id
        )


def _handle_forum_discard_replaced_work(item):
    """Outbox handler: deal with the forum account a reconnection left behind.

    Signing up gives somebody a Discourse account before they have proved which
    archived one is theirs. Reclaiming moves them onto the archived account and
    that first one becomes an orphan -- holding the real email address, which
    Discourse will then refuse to give to the account they actually use.

    So the address comes off it first, and then it is deleted if it can be:
    not when somebody wrote in it, and not when it is an admin or moderator,
    which Discourse refuses and which may be the account the forum is run
    from. Either of those is left for a person, and reported.

    Done here rather than in the claim itself because the claim runs while a
    returning student is clicking a link in an email. A slow or unreachable
    forum must not be able to fail that.
    """
    payload = item.payload or {}
    remote_user_id = payload.get("remote_user_id")
    external_id = payload.get("external_id")
    if not remote_user_id and not external_id:
        return

    service = get_forum_service()
    if not service.is_ready():
        # Nothing to delete it with. Left to retry rather than marked done, so
        # the orphan is not forgotten while the integration is switched off.
        raise ExternalServiceError(
            "The forum integration is not ready, so the replaced account "
            f"{remote_user_id} cannot be removed yet."
        )

    try:
        if not remote_user_id:
            # Never recorded here; the forum knows it by identity, if at all.
            try:
                remote_user_id = service.provider.get_remote_user_by_external_id(
                    external_id
                ).get("id")
            except ForumProviderError as exc:
                if "failed (404)" not in str(exc):
                    raise
            if not remote_user_id:
                return  # nothing on the forum under that identity
        released = bool(external_id) and service.provider.release_address(
            remote_user_id, external_id, imported_email_for("replaced", external_id),
        )
        deleted, reason = service.provider.delete_remote_user(remote_user_id)
    except ForumProviderError as exc:
        raise ExternalServiceError(
            f"Could not remove the replaced forum account {remote_user_id}: {exc}"
        ) from exc

    if deleted:
        current_app.logger.info(
            "Removed the forum account left behind by a reconnection: %s", remote_user_id
        )
    else:
        # Retrying will not change why it stayed, so this stops here and asks
        # for a person to look.
        current_app.logger.warning(
            "The forum account %s left behind by a reconnection was not removed: %s",
            remote_user_id, reason,
        )
        queue_curated_admin_notification(
            ADMIN_ERROR_CHANNEL,
            "forum_replaced_account_kept",
            _("A reconnected member left a forum account behind that could not be removed."),
            payload={
                "remote_user_id": remote_user_id,
                "reason": reason,
                "address_released": released,
                "what_to_do": (
                    "Its address has been moved to a placeholder, so the member's "
                    "reclaimed account works. Move anything worth keeping across, "
                    "take away admin or moderator rights once the reclaimed "
                    "account has them, and delete the leftover by hand."
                    if released else
                    "Move the posts to the member's reclaimed account or delete "
                    "the leftover one by hand. Until then its email address "
                    "cannot be given to the account they actually use."
                ),
            },
            target_user=item.user,
            commit=False,
        )

    # Now the account they kept can be given their address, which the leftover
    # was holding -- so a sync that ran before this could not.
    if deleted or released:
        kept = item.user
        if kept is not None and kept.member is not None:
            enqueue_forum_sync(kept.member, reason="forum_replaced_account_removed")


def forum_cleanup_waiting(user):
    """The removal of the forum account a reconnect left behind, while it has
    not happened: the work item (waiting, or given up), or None."""
    if user is None:
        return None
    return db.session.execute(
        db.select(ExternalWorkItem)
        .where(
            ExternalWorkItem.user_id == user.id,
            ExternalWorkItem.kind == ExternalWorkItem.KIND_FORUM_DISCARD_REPLACED,
            ExternalWorkItem.status.in_([
                ExternalWorkItem.STATUS_PENDING, ExternalWorkItem.STATUS_PROCESSING, ExternalWorkItem.STATUS_FAILED,
            ]),
        )
        .order_by(ExternalWorkItem.id.desc())
    ).scalars().first()


def cleanup_then_sync(user):
    """For an administrator: deal with what a reconnect left on the forum, then
    sync -- in that order, now. ``(result, waiting)``: the sync's result, or
    None with the cleanup that could not be finished."""
    if not finish_forum_cleanup_for(user):
        return None, forum_cleanup_waiting(user)
    result, _service = sync_member_forum_state(user.member)
    return result, None


def finish_forum_cleanup_for(user):
    """Deal with what a reconnect left on the forum, before handing this person over.

    The account a reconnect leaves behind holds the person's address until the
    worker takes it off, and Discourse will not sign anybody in to an account
    whose address another one holds: it answers with a bare "the change you
    wanted was rejected". The worker runs every minute or so, and somebody who
    has just been told "welcome back" clicks straight through to the forum.

    So it is done here first, for this person only. Returns whether nothing is
    left outstanding -- False while it is failing or another worker holds it,
    in which case sending them on would only show them that page.
    """
    if user is None:
        return True
    kinds = [ExternalWorkItem.KIND_FORUM_DISCARD_REPLACED]
    try_now_for(user.id, kinds)
    return pending_count(kinds=kinds, user_id=user.id) == 0


register_handler(ExternalWorkItem.KIND_FORUM_SYNC, _handle_forum_sync_work)
register_handler(ExternalWorkItem.KIND_FORUM_ANONYMISE, _handle_forum_anonymise_work)
register_handler(ExternalWorkItem.KIND_FORUM_RENAME, _handle_forum_rename_work)
register_handler(
    ExternalWorkItem.KIND_FORUM_DISCARD_REPLACED, _handle_forum_discard_replaced_work
)
