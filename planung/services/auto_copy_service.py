"""Auto-copy side-effects for planning saves."""

from __future__ import annotations

from datetime import date
import logging


logger = logging.getLogger(__name__)


def trigger_auto_copy_for_plan(*, plan_date: date, plan_data: dict, user_id: int | None = None) -> str | None:
    """Trigger copy-to-playout/archive if feature flags and payload allow it.

    Returns the Celery task ID or None if no copy was started.
    Saves the task ID on the TagesPlan record for later status checks.
    """
    from media_files.config import (
        get_video_auto_copy_on_schedule,
        get_video_auto_copy_to_archive,
        get_video_auto_copy_to_playout,
    )

    auto_copy_enabled = get_video_auto_copy_on_schedule()
    copy_to_archive = get_video_auto_copy_to_archive()
    copy_to_playout = get_video_auto_copy_to_playout()

    if bool(plan_data.get("draft")):
        return None
    if not auto_copy_enabled:
        return None
    if not (copy_to_archive or copy_to_playout):
        return None

    numbers = [item.get("number") for item in plan_data.get("items", []) if item.get("number")]
    if not numbers:
        return None

    try:
        from media_files.tasks import copy_videos_for_plan
    except ImportError:
        logger.warning("media_files module not available, skipping auto-copy")
        return None

    logger.info(
        "Triggering auto-copy for %s videos for plan %s (archive=%s, playout=%s)",
        len(numbers),
        plan_date,
        copy_to_archive,
        copy_to_playout,
    )
    try:
        async_result = copy_videos_for_plan.delay(numbers, plan_date, user_id=user_id)
    except AttributeError:
        copy_videos_for_plan(numbers, plan_date, user_id=user_id)
        return None

    # Save task ID on the plan for future status checks
    from planung.models import TagesPlan
    TagesPlan.objects.filter(datum=plan_date).update(copy_task_id=async_result.id)
    return async_result.id


def copy_to_saved_plans(number: int, user_id: int | None = None) -> int:
    """Copy a new version of a video for the saved days it is planned on.

    Saving a day copies its files once; a version made afterwards would only
    arrive when somebody saves the day again. Returns the number of weeks.
    """
    from django.utils import timezone
    from media_files.config import get_video_auto_copy_on_schedule
    from media_files.tasks import copy_videos_for_plan
    from planung.models import TagesPlan
    from planung.selectors import planned_entries

    if not get_video_auto_copy_on_schedule():
        return 0
    days = TagesPlan.objects.filter(datum__gte=timezone.localdate()).values_list("datum", flat=True)
    weeks = {}
    for entry in planned_entries(days):
        if entry["number"] == number and not entry["plan"].json_plan.get("draft"):
            weeks.setdefault(entry["date"].isocalendar()[:2], entry["date"])
    for day in weeks.values():
        copy_videos_for_plan.delay([number], day, user_id=user_id)
    return len(weeks)
