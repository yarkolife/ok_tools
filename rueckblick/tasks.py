"""Background jobs: render every review of a year, send the mails."""

from celery import shared_task


@shared_task
def build_all_task(year: int) -> int:
    """Count and render the reviews of everybody with a broadcast in the year."""
    from .services.build import build_all

    return build_all(year)


@shared_task(ignore_result=True)
def send_due_mails_task() -> int:
    """Mail the next few reviews waiting in the queue (every minute)."""
    from .services.mail import send_due

    return send_due()


@shared_task
def build_channel_task(year: int) -> bool:
    """Count and render the channel's own year."""
    from .services.build import build_channel

    return bool(build_channel(year))
