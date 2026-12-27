"""Declarations of the event types this installation knows about.

The catalogue is the one agreed in ``plans/notifications-digest-plan.md``.
Adding a type here needs no migration: the configuration rows are
synchronised from this registry after ``migrate``.
"""

from django.utils.translation import gettext_lazy as _
from notifications.registry import CATEGORY_ACTION_REQUIRED
from notifications.registry import CATEGORY_INFO
from notifications.registry import CATEGORY_PROBLEM
from notifications.registry import SOURCE_SCAN
from notifications.registry import SOURCE_SIGNAL
from notifications.registry import EventType
from notifications.registry import ParamSpec
from notifications.registry import register


# ---------------------------------------------------------------------------
# rental
# ---------------------------------------------------------------------------

RENTAL_NEW_REQUEST = register(EventType(
    code='rental.new_request',
    module='rental',
    label=_('Rental request waiting for confirmation'),
    description=_(
        'A person submitted a rental request that a staff member has to '
        'review and confirm.'),
    message=_('{project_name} ({user})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='rental.RentalRequest',
    settings_flag='RENTAL_ENABLED',
))

# Expectation: recomputed on every render, never stored. A rental moved to
# another day has to disappear without leaving a row behind.
RENTAL_PICKUP_DUE = register(EventType(
    code='rental.pickup_due_today',
    module='rental',
    label=_('Equipment to hand out'),
    description=_('Reserved equipment whose pick-up date is reached.'),
    message=_('{project_name} ({user})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    expectation=True,
    model='rental.RentalRequest',
    settings_flag='RENTAL_ENABLED',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days ahead'),
            default=0,
            help_text=_('0 shows today only, 1 also shows tomorrow.'),
        ),
    ),
))

RENTAL_RETURN_DUE = register(EventType(
    code='rental.return_due_today',
    module='rental',
    label=_('Equipment due back'),
    description=_('Issued equipment whose return date is reached.'),
    message=_('{project_name} ({user})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    expectation=True,
    model='rental.RentalRequest',
    settings_flag='RENTAL_ENABLED',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days ahead'),
            default=0,
            help_text=_('0 shows today only, 1 also shows tomorrow.'),
        ),
    ),
))

RENTAL_ROOM_DUE = register(EventType(
    code='rental.room_due_today',
    module='rental',
    label=_('Rooms to open today'),
    description=_(
        'Confirmed room bookings that require somebody to be present.'),
    message=_('{start}: {room} — {project_name} ({user})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    expectation=True,
    model='rental.RoomRental',
    settings_flag='RENTAL_ENABLED',
))

RENTAL_PICKUP_OVERDUE = register(EventType(
    code='rental.pickup_overdue',
    module='rental',
    label=_('Equipment was not picked up'),
    description=_(
        'The agreed pick-up time has passed and the reservation still '
        'requires staff attention.'),
    message=_('{project_name} ({user}), {days_late} days late'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='rental.RentalRequest',
    settings_flag='RENTAL_ENABLED',
    params=(
        ParamSpec(
            name='grace_hours',
            label=_('Grace period (hours)'),
            default=2,
            help_text=_(
                'Wait this long after the agreed pick-up before alerting.'),
        ),
    ),
))

# Stored, so that the escalation steps stay visible in the feed.
RENTAL_OVERDUE = register(EventType(
    code='rental.return_overdue',
    module='rental',
    label=_('Equipment overdue'),
    description=_('Issued equipment that was not returned in time.'),
    message=_('{project_name} ({user}), {days_late} days late'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='rental.RentalRequest',
    settings_flag='RENTAL_ENABLED',
    params=(
        ParamSpec(
            name='grace_days',
            label=_('Grace period (days)'),
            default=1,
            help_text=_('Report only after the return is this many days late.'),
        ),
        ParamSpec(
            name='escalate_every',
            label=_('Repeat every (days)'),
            default=7,
            help_text=_('Raise the entry again after this many days.'),
        ),
    ),
))


RENTAL_ISSUE_REPORTED = register(EventType(
    code='rental.issue_reported',
    module='rental',
    label=_('Problem reported with rented equipment'),
    description=_('Somebody recorded damage or a defect on a rental.'),
    message=_('{item}: {issue} ({severity})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='rental.RentalIssue',
    settings_flag='RENTAL_ENABLED',
))


# ---------------------------------------------------------------------------
# licenses
# ---------------------------------------------------------------------------

LICENSE_NEW_UNCONFIRMED = register(EventType(
    code='licenses.new_unconfirmed',
    module='licenses',
    label=_('New license waiting for confirmation'),
    description=_(
        'Confirmation is the current blocker. The video and broadcast '
        'assets are checked only after this step is complete.'),
    message=_('License {number}: {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='licenses.License',
    settings_flag='LICENSES_ENABLED',
))

LICENSE_UNCONFIRMED_AGING = register(EventType(
    code='licenses.unconfirmed_aging',
    module='licenses',
    label=_('License unconfirmed for too long'),
    description=_('The license has been waiting for confirmation for a while.'),
    message=_('License {number}: {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='licenses.License',
    settings_flag='LICENSES_ENABLED',
    params=(
        ParamSpec(
            name='days',
            label=_('Days to wait'),
            default=7,
            help_text=_('Report a license once it has waited this many days.'),
        ),
        ParamSpec(
            name='lookback_days',
            label=_('Maximum pending age (days)'),
            default=90,
            help_text=_(
                'Ignore legacy records older than this instead of turning '
                'the notification centre into an archive cleanup list.'),
        ),
    ),
))

# The download task is only ever started by hand from the license admin, so
# without this nobody learns that an author uploaded something.
LICENSE_MEDIATHEK_LOGIN_LOST = register(EventType(
    code='licenses.mediathek_login_lost',
    module='licenses',
    label=_('Media library login no longer works'),
    description=_(
        'The media library refused the stored login, so no statistics are '
        'collected. Log in again under Licenses configuration.'),
    message=_('{user}: {error}'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SIGNAL,
    model='licenses.LicensesConfig',
    settings_flag='LICENSES_ENABLED',
))

LICENSE_NEXTCLOUD_PENDING = register(EventType(
    code='licenses.nextcloud_download_pending',
    module='licenses',
    label=_('Uploaded video waiting to be downloaded'),
    description=_(
        'An author uploaded a video to Nextcloud and it is not on a storage '
        'location yet.'),
    message=_('License {number}: {filename}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='licenses.License',
    settings_flag='LICENSES_ENABLED',
))


LICENSE_CONFIRMED_WITHOUT_VIDEO = register(EventType(
    code='licenses.confirmed_without_video',
    module='licenses',
    label=_('Confirmed license without a video file'),
    description=_(
        'Confirmation is complete, but no available full video was found. '
        'Link or import the video before continuing the broadcast workflow.'),
    message=_('License {number}: {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='licenses.License',
    settings_flag='LICENSES_ENABLED',
    params=(
        ParamSpec(
            name='wait_days',
            label=_('Wait after confirmation (days)'),
            default=3,
            help_text=_(
                'Allow uploads and automatic indexing to finish before '
                'asking staff to follow up.'),
        ),
        ParamSpec(
            name='days',
            label=_('Confirmed within (days)'),
            default=60,
            help_text=_('Only look at licenses confirmed recently.'),
        ),
    ),
))


# ---------------------------------------------------------------------------
# media_files
# ---------------------------------------------------------------------------

MEDIA_NEW_VIDEO = register(EventType(
    code='media_files.new_video',
    module='media_files',
    label=_('New video found'),
    description=_('The storage scan picked up a video that nobody checked.'),
    message=_('{filename} ({storage})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='media_files.VideoFile',
    settings_flag='MEDIA_FILES_ENABLED',
))

# The norm is the configured encoding preset, never a hard-coded number.
MEDIA_FORMAT_MISMATCH = register(EventType(
    code='media_files.format_mismatch',
    module='media_files',
    label=_('Video format has to be converted'),
    description=_(
        'Resolution or frame rate differ from the configured encoding '
        'preset, so the file has to be transcoded.'),
    message=_('{filename}: {deviation}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='media_files.VideoFile',
    settings_flag='MEDIA_FILES_ENABLED',
    params=(
        ParamSpec(
            name='days',
            label=_('Added within (days)'),
            default=30,
            help_text=_('Only check files that appeared recently.'),
        ),
    ),
))

MEDIA_PLANNED_UNFIT = register(EventType(
    code='media_files.planned_unfit',
    module='media_files',
    label=_('Planned video is not fit for broadcast'),
    description=_(
        'A video planned for the next days has the wrong format, no sound, '
        'or is damaged.'),
    message=_('{date}, {start}: {number} {title} ({reasons})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='media_files.VideoFile',
    settings_flag='MEDIA_FILES_ENABLED',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days ahead'),
            default=3,
            help_text=_('How far ahead the plan is checked for unfit files.'),
        ),
    ),
))

# What a reel is asked for. A reel advertises something the audience can watch,
# so a repeat that is nowhere online has nothing to link to; whether such a
# repeat should still be promoted is an editorial decision, not a fixed rule.
REEL_SCOPE_PREMIERES = 'premieres'
REEL_SCOPE_PREMIERES_AND_MEDIATHEK = 'premieres_and_mediathek'
REEL_SCOPE_CHOICES = (
    (REEL_SCOPE_PREMIERES_AND_MEDIATHEK,
     _('Premieres and repeats with a Mediathek URL')),
    (REEL_SCOPE_PREMIERES, _('Premieres only')),
)
REEL_SCOPE_PARAM = ParamSpec(
    name='scope',
    label=_('Which broadcasts need a reel'),
    default=REEL_SCOPE_PREMIERES_AND_MEDIATHEK,
    kind='choice',
    choices=REEL_SCOPE_CHOICES,
    help_text=_('A premiere is a licence that has no contribution yet. A '
                'repeat without a Mediathek URL is never reported, because '
                'the reel would have nothing to point at.'),
)


# Reel and cover are two separate types on purpose: a channel may produce
# covers but no reels, and one combined type could not be switched off
# halfway.
MEDIA_MISSING_REEL = register(EventType(
    code='media_files.missing_reel',
    module='media_files',
    label=_('Planned own production without a reel'),
    description=_(
        'The full video of the own production is available and it is '
        'scheduled, but no reel was rendered yet (the license does not have '
        'to be confirmed). Only premieres '
        '(no contribution yet) and repeats that already have a Mediathek URL '
        'are reported — a repeat without a Mediathek link has nothing for '
        'the reel to point at.'),
    message=_('{date}: {number} {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='licenses.License',
    settings_flag='MEDIA_FILES_ENABLED',
    feature_check='tools.reel_posts.reel_studio_active',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days before broadcast'),
            default=3,
            help_text=_('Warn this many days before the broadcast date.'),
        ),
        REEL_SCOPE_PARAM,
    ),
))

MEDIA_MISSING_COVER = register(EventType(
    code='media_files.missing_cover',
    module='media_files',
    label=_('Planned own production without a cover'),
    description=_(
        'The license is confirmed, its full video is available and its '
        'premiere is scheduled, but no cover image exists.'),
    message=_('{date}: {number} {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='licenses.License',
    settings_flag='MEDIA_FILES_ENABLED',
    # Only where covers are generated; otherwise every premiere would count
    # as missing one.
    feature_check='media_files.utils.cover_generation_active',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days before broadcast'),
            default=3,
            help_text=_('Warn this many days before the broadcast date.'),
        ),
    ),
))


MEDIA_ORPHAN_VIDEO = register(EventType(
    code='media_files.orphan_video',
    module='media_files',
    label=_('Video without a license'),
    description=_('A video file could not be linked to any license.'),
    message=_('{filename} ({storage})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='media_files.VideoFile',
    settings_flag='MEDIA_FILES_ENABLED',
    params=(
        ParamSpec(
            name='storage_location_ids',
            label=_('Storage locations to monitor'),
            default=(),
            help_text=_(
                'Only files in the selected locations are checked. No '
                'location means no unlinked-video notifications.'),
            kind='storage_locations',
        ),
        ParamSpec(
            name='grace_hours',
            label=_('Automatic linking grace period (hours)'),
            default=24,
            help_text=_(
                'Alert only after automatic license linking had time to run.'),
        ),
        ParamSpec(
            name='days',
            label=_('Added within (days)'),
            default=30,
            help_text=_('Only report files that appeared recently.'),
        ),
    ),
))

MEDIA_OPERATION_FAILED = register(EventType(
    code='media_files.operation_failed',
    module='media_files',
    label=_('File operation failed'),
    description=_('A render, transcode or copy job ended with an error.'),
    message=_('{operation}: {filename}'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SIGNAL,
    model='media_files.VideoFile',
    settings_flag='MEDIA_FILES_ENABLED',
))

MEDIA_STORAGE_LOW = register(EventType(
    code='media_files.storage_low',
    module='media_files',
    label=_('Storage is running out of space'),
    description=_('A storage location has little free space left.'),
    message=_('{name}: {free_percent}% free ({free_gb} GB)'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SCAN,
    model='media_files.StorageLocation',
    settings_flag='MEDIA_FILES_ENABLED',
    params=(
        ParamSpec(
            name='threshold_percent',
            label=_('Warn below (%)'),
            default=10,
            help_text=_('Report when less than this share of space is free.'),
        ),
    ),
))

MEDIA_STORAGE_UNAVAILABLE = register(EventType(
    code='media_files.storage_unavailable',
    module='media_files',
    label=_('Storage is unavailable'),
    description=_(
        'An active storage location cannot be read and needs technical '
        'attention.'),
    message=_('{name}: {path}'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SCAN,
    model='media_files.StorageLocation',
    settings_flag='MEDIA_FILES_ENABLED',
))

MEDIA_STORAGE_DOWN = register(EventType(
    code='media_files.storage_down',
    module='media_files',
    label=_('Network share lost'),
    description=_(
        'A storage the server mounts itself (network share or other disk) '
        'stopped answering.'),
    message=_('{name}: {error}'),
    # Action required: copies, renders and exports on this storage fail
    # until it is back, so subscribers get it at once, not in the summary.
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='media_files.StorageLocation',
    settings_flag='MEDIA_FILES_ENABLED',
))

MEDIA_STORAGE_BACK = register(EventType(
    code='media_files.storage_back',
    module='media_files',
    label=_('Network share back'),
    description=_(
        'A storage that had stopped answering is reachable again.'),
    message=_('{name}'),
    category=CATEGORY_INFO,
    source=SOURCE_SIGNAL,
    model='media_files.StorageLocation',
    settings_flag='MEDIA_FILES_ENABLED',
))

MEDIA_REEL_POST_TODAY = register(EventType(
    code='media_files.reel_post_today',
    module='media_files',
    label=_('Post the reel today'),
    description=_(
        'A reel is ready for a contribution airing today and has to be '
        'published manually. Like the missing-reel check, only premieres and '
        'repeats with a Mediathek URL are reported.'),
    message=_('{start}: {number} {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='licenses.License',
    settings_flag='MEDIA_FILES_ENABLED',
    feature_check='tools.reel_posts.reel_studio_active',
    params=(REEL_SCOPE_PARAM,),
))


# ---------------------------------------------------------------------------
# reminders -- staff written, not derived from any data
# ---------------------------------------------------------------------------

MANUAL_REMINDER = register(EventType(
    code='reminders.manual',
    module='reminders',
    label=_('Manual reminder'),
    description=_(
        'A recurring or one-off reminder entered by staff under '
        '"Manual reminders". Everybody subscribed to this channel receives '
        'it on the day it is due.'),
    message=_('{title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    # Deliberately no `model`: visibility must follow the subscription alone,
    # not admin rights on the reminder object, so any staff member can be
    # reminded of something they do not administer.
))


# ---------------------------------------------------------------------------
# austausch
# ---------------------------------------------------------------------------

EXCHANGE_IMPORT_FAILED = register(EventType(
    code='austausch.import_failed',
    module='austausch',
    label=_('Exchange import failed'),
    description=_('Downloading or importing exchange material did not work.'),
    message=_('{filename}: {error}'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SIGNAL,
    model='austausch.ExchangeItem',
    settings_flag='AUSTAUSCH_ENABLED',
))

EXCHANGE_NEW_ITEMS = register(EventType(
    code='austausch.new_items',
    module='austausch',
    label=_('New material in the exchange'),
    description=_('The exchange folder scan found material not imported yet.'),
    message=_('{title} ({channel})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='austausch.ExchangeItem',
    settings_flag='AUSTAUSCH_ENABLED',
    params=(
        ParamSpec(
            name='days',
            label=_('Discovered within (days)'),
            default=14,
            help_text=_('Ignore material discovered longer ago than this.'),
        ),
    ),
))


# ---------------------------------------------------------------------------
# planung
# ---------------------------------------------------------------------------

# The most expensive event in the catalogue: a missing plan is dead air.
PLAN_MISSING = register(EventType(
    code='planung.plan_missing',
    module='planung',
    label=_('No broadcast plan'),
    description=_('There is no plan for one of the next days, or it is empty.'),
    message=_('{date}'),
    # Editorial work, not a technical fault: it belongs in the counter.
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='planung.TagesPlan',
    settings_flag='PLANUNG_ENABLED',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days ahead'),
            default=2,
            help_text=_('How many days ahead the plan has to exist.'),
        ),
    ),
))

PLAN_MISSING_VIDEO = register(EventType(
    code='planung.plan_missing_video',
    module='planung',
    label=_('Planned entry without a video file'),
    description=_('A number in the plan has no available video file.'),
    message=_('{date}, {start}: {number} {title}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='planung.TagesPlan',
    settings_flag='PLANUNG_ENABLED',
    params=(
        ParamSpec(
            name='horizon_days',
            label=_('Days ahead'),
            default=3,
            help_text=_('How far ahead the plan is checked for missing media.'),
        ),
    ),
))


PLAN_LIVE_TODAY = register(EventType(
    code='planung.live_today',
    module='planung',
    label=_('Live broadcast today'),
    description=_(
        'A planned live contribution is streamed today and needs no video '
        'file, cover or reel.'),
    message=_('{start}: {number} {title}'),
    category=CATEGORY_INFO,
    source=SOURCE_SCAN,
    expectation=True,
    model='planung.TagesPlan',
    settings_flag='PLANUNG_ENABLED',
))


PLAN_NOT_AIRED = register(EventType(
    code='planung.not_aired',
    module='planung',
    label=_('Scheduled entry did not go on air'),
    description=_(
        'The playout reported a scheduled start that never actually began.'),
    message=_('{scheduled_at}: {filename}'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SCAN,
    model='planung.AirReport',
    settings_flag='PLANUNG_ENABLED',
    params=(
        ParamSpec(
            name='grace_minutes',
            label=_('Start grace period (minutes)'),
            default=5,
            help_text=_(
                'Allow a short playout delay before reporting a missed '
                'broadcast.'),
        ),
        ParamSpec(
            name='days',
            label=_('Look back (days)'),
            default=3,
            help_text=_('How far back missed broadcasts are reported.'),
        ),
    ),
))


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------

# Addressed to whoever started the job, not to the module subscribers.
TOOLS_JOB_FINISHED = register(EventType(
    code='tools.job_finished',
    module='tools',
    label=_('Render job finished'),
    description=_('A slideshow or audio job you started has ended.'),
    message=_('{job}: {status}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    settings_flag='TOOLS_ENABLED',
))

TOOLS_JOB_FAILED = register(EventType(
    code='tools.job_failed',
    module='tools',
    label=_('Render job failed'),
    description=_(
        'A slideshow or audio job needs attention after ending with an '
        'error.'),
    message=_('{job}: {status}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    settings_flag='TOOLS_ENABLED',
))

TOOLS_REEL_SUGGESTIONS_FAILED = register(EventType(
    code='tools.reel_suggestions_failed',
    module='tools',
    label=_('Suggestions for a reel failed'),
    description=_(
        'The parts and hooks of a coming broadcast could not be prepared at '
        'night, three times in a row. The reel can be made by hand.'),
    message=_('{number} {title}: {error}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='tools.ReelPreparation',
    settings_flag='TOOLS_ENABLED',
    feature_check='tools.reel_posts.reel_studio_active',
))

TOOLS_INSTAGRAM_POST_FAILED = register(EventType(
    code='tools.instagram_post_failed',
    module='tools',
    label=_('Instagram post failed'),
    description=_(
        'An approved reel could not be published on Instagram. The post shows '
        'the reason; approve it again once it is fixed.'),
    message=_('{post}: {error}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='tools.ReelPost',
    settings_flag='TOOLS_ENABLED',
    feature_check='tools.reel_posts.instagram_active',
))

TOOLS_FACEBOOK_POST_FAILED = register(EventType(
    code='tools.facebook_post_failed',
    module='tools',
    label=_('Facebook reel failed'),
    description=_(
        'A reel published on Instagram could not be published on the Facebook '
        'page. Instagram is not affected; the post shows the reason and can be '
        'sent to Facebook again.'),
    message=_('{post}: {error}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='tools.ReelPost',
    settings_flag='TOOLS_ENABLED',
    feature_check='tools.reel_posts.facebook_active',
))

BEITRAEGE_SUBMITTED = register(EventType(
    code='beitraege.submitted',
    module='beitraege',
    label=_('Post waiting for approval'),
    description=_(
        'A post (photos and text for Instagram, Facebook and the website) was '
        'submitted. Approvers of its topic and of every topic can check and '
        'approve it; one approval publishes it on all its platforms.'),
    message=_('{thema}: {titel}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    settings_flag='BEITRAEGE_ENABLED',
))

BEITRAEGE_REJECTED = register(EventType(
    code='beitraege.rejected',
    module='beitraege',
    label=_('Post sent back'),
    description=_('An approver sent a post back to its author with a reason.'),
    message=_('{titel}: {grund}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    settings_flag='BEITRAEGE_ENABLED',
))

BEITRAEGE_CHANGED = register(EventType(
    code='beitraege.changed',
    module='beitraege',
    label=_('Post changed by an approver'),
    description=_(
        'An approver corrected a post before approving it, instead of sending '
        'it back. The author is told what the post looks like now.'),
    message=_('{titel}: {von}'),
    category=CATEGORY_INFO,
    source=SOURCE_SIGNAL,
    settings_flag='BEITRAEGE_ENABLED',
))

BEITRAEGE_WITHDRAWN = register(EventType(
    code='beitraege.withdrawn',
    module='beitraege',
    label=_('Post withdrawn'),
    description=_(
        'An approver took a published post off one or more platforms again '
        '(the website keeps it in its trash).'),
    message=_('{titel}: {plattformen}'),
    category=CATEGORY_INFO,
    source=SOURCE_SIGNAL,
    settings_flag='BEITRAEGE_ENABLED',
))

BEITRAEGE_FAILED = register(EventType(
    code='beitraege.failed',
    module='beitraege',
    label=_('Post could not be published'),
    description=_(
        'An approved post could not be published on one or more platforms. The '
        'other platforms are not affected; the post shows the reason and can be '
        'published again.'),
    message=_('{titel}: {fehler}'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SIGNAL,
    settings_flag='BEITRAEGE_ENABLED',
))

BEITRAEGE_BY_HAND_OPEN = register(EventType(
    code='beitraege.by_hand_open',
    module='beitraege',
    label=_('Not published by hand yet'),
    description=_(
        'In the evening: reels and posts for Instagram and Facebook that '
        'nobody has marked as published in the app on the phone. The time is '
        'set in the post configuration. Closes by itself when all of them '
        'are marked.'),
    message=_('{anzahl} open: {titel}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    settings_flag='BEITRAEGE_ENABLED',
    feature_check='beitraege.by_hand.is_switched_on',
))

TOOLS_INSTAGRAM_STORY_REMINDER = register(EventType(
    code='tools.instagram_story_reminder',
    module='tools',
    label=_('Share the reel as a story'),
    description=_(
        'Half an hour after a reel was published on Instagram: share it as a '
        'story and add the Mediathek link as a link sticker. Instagram does '
        'not allow stickers through its API, so this step stays manual.'),
    message=_('{title}: {mediathek}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='tools.ReelPost',
    settings_flag='TOOLS_ENABLED',
    feature_check='tools.reel_posts.instagram_active',
))

TOOLS_INSTAGRAM_TOKEN_FAILED = register(EventType(
    code='tools.instagram_token_failed',
    module='tools',
    label=_('Instagram token could not be renewed'),
    description=_(
        'The Instagram access token expires 60 days after its last renewal. '
        'Enter a new token in the Tools configuration before it runs out.'),
    message=_('{error}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='tools.ToolsConfig',
    settings_flag='TOOLS_ENABLED',
    feature_check='tools.reel_posts.instagram_active',
))


# ---------------------------------------------------------------------------
# system
# ---------------------------------------------------------------------------

SYSTEM_UPDATE_AVAILABLE = register(EventType(
    code='system.update_available',
    module='system',
    label=_('New OK-Tools version'),
    description=_(
        'A new signed version of OK-Tools can be installed (System -> Update).'),
    message=_('OK-Tools {version} can be installed'),
    category=CATEGORY_INFO,
    source=SOURCE_SIGNAL,
    superuser_only=True,
))

SYSTEM_UPDATE_DONE = register(EventType(
    code='system.update_done',
    module='system',
    label=_('Update finished'),
    description=_('An update or a rollback asked for on the update page finished.'),
    message=_('{action} {version}: {message}'),
    category=CATEGORY_INFO,
    source=SOURCE_SIGNAL,
    superuser_only=True,
))

SYSTEM_UPDATE_FAILED = register(EventType(
    code='system.update_failed',
    module='system',
    label=_('Update failed'),
    description=_(
        'An update did not start, failed or was rolled back; the page System -> '
        'Update shows why.'),
    message=_('{action} {version}: {state} - {message}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    superuser_only=True,
))

SYSTEM_TASK_FAILURES = register(EventType(
    code='system.task_failures',
    module='system',
    label=_('Background tasks are failing'),
    description=_(
        'Celery recorded failed tasks, for example a database backup that '
        'did not run.'),
    message=_('{task}: {count} failures'),
    category=CATEGORY_PROBLEM,
    source=SOURCE_SCAN,
    superuser_only=True,
    params=(
        ParamSpec(
            name='hours',
            label=_('Look back (hours)'),
            default=24,
            help_text=_('How far back failed tasks are counted.'),
        ),
    ),
))


LICENSES_CHANGE_REQUEST = register(EventType(
    code='licenses.change_request',
    module='licenses',
    label=_('Change request for a license waiting for a decision'),
    description=_('A user asks to change a license that is already confirmed.'),
    message=_('{number} – {fields}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='licenses.License',
))

# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

REGISTRATION_NEW_PROFILE = register(EventType(
    code='registration.new_profile',
    module='registration',
    label=_('New registration waiting for verification'),
    description=_('Somebody registered and the profile is not verified yet.'),
    message=_('{name} ({email})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='registration.Profile',
))

REGISTRATION_CHANGE_REQUEST = register(EventType(
    code='registration.change_request',
    module='registration',
    label=_('Change request waiting for a decision'),
    description=_('A user asks to change data that were already checked.'),
    message=_('{name}: {fields}'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SIGNAL,
    model='registration.Profile',
))

REGISTRATION_UNVERIFIED_AGING = register(EventType(
    code='registration.unverified_aging',
    module='registration',
    label=_('Profile unverified for too long'),
    description=_('The profile has been waiting for verification for a while.'),
    message=_('{name} ({email})'),
    category=CATEGORY_ACTION_REQUIRED,
    source=SOURCE_SCAN,
    model='registration.Profile',
    params=(
        ParamSpec(
            name='days',
            label=_('Days to wait'),
            default=14,
            help_text=_('Report a profile once it has waited this many days.'),
        ),
        ParamSpec(
            name='lookback_days',
            label=_('Maximum pending age (days)'),
            default=90,
            help_text=_(
                'Ignore legacy records older than this instead of turning '
                'the notification centre into an archive cleanup list.'),
        ),
    ),
))
