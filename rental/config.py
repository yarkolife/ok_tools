"""Configuration helpers for rental module with env fallbacks."""

import os
from django.conf import settings
from typing import List

from .closed_days import closed_days_for_pages
from .closed_days import upcoming_closures
from .working_hours import get_working_hours_by_weekday
from .working_hours import get_working_hours_summary


def get_rental_user_request_requires_approval():
    """Get whether user rental requests require approval."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        return config.user_request_requires_approval
    except Exception:
        # Fallback to env variable for backward compatibility
        value = os.getenv('RENTAL_USER_REQUEST_REQUIRES_APPROVAL', 'false')
        return str(value).lower() in ('true', '1', 'yes', 'on')


def get_rental_show_item_photos():
    """Get whether to show inventory item photos on rental frontends."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        return config.show_item_photos
    except Exception:
        value = os.getenv('RENTAL_SHOW_ITEM_PHOTOS', 'false')
        return str(value).lower() in ('true', '1', 'yes', 'on')


def get_rental_scan_sound_enabled():
    """Get whether barcode scanning plays a success/error tone."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        return config.scan_sound_enabled
    except Exception:
        value = os.getenv('RENTAL_SCAN_SOUND_ENABLED', 'false')
        return str(value).lower() in ('true', '1', 'yes', 'on')


def get_rental_show_room_photos():
    """Get whether to show room photos on rental frontends."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        return config.show_room_photos
    except Exception:
        value = os.getenv('RENTAL_SHOW_ROOM_PHOTOS', 'false')
        return str(value).lower() in ('true', '1', 'yes', 'on')


def get_rental_site_base_url():
    """Get site base URL for rental approval links."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        if config.site_base_url:
            return config.site_base_url
    except Exception:
        pass
    
    # Fallback to env variable or settings
    return os.getenv('SITE_BASE_URL', '') or getattr(settings, 'SITE_BASE_URL', '')


def get_rental_request_url_template():
    """Get rental request URL template."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        if config.request_url_template:
            return config.request_url_template
    except Exception:
        pass
    
    # Fallback to env variable
    return os.getenv('RENTAL_REQUEST_URL_TEMPLATE', '')


def get_rental_approval_recipient_emails() -> List[str]:
    """Get list of approval recipient email addresses."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        emails = config.get_approval_recipient_emails_list()
        if emails:
            return emails
    except Exception:
        pass
    
    # Fallback to env variable
    env_value = os.getenv('RENTAL_APPROVAL_RECIPIENT_EMAILS', '')
    if env_value:
        return [email.strip() for email in env_value.split(',') if email.strip()]
    return []


def get_rental_approval_token_max_age_seconds():
    """Get approval token max age in seconds."""
    try:
        from .models import RentalConfig
        config = RentalConfig.get_config()
        return config.approval_token_max_age_seconds
    except Exception:
        # Fallback to env variable
        try:
            return int(os.getenv('RENTAL_APPROVAL_TOKEN_MAX_AGE_SECONDS', '604800'))
        except ValueError:
            return 604800  # 7 days default


def get_rental_working_hours():
    """Hours by weekday ("0" = Monday) and the closed dates ("2027-01-06")."""
    try:
        return {**get_working_hours_by_weekday(), **closed_days_for_pages()}
    except Exception:
        return {}


def get_rental_upcoming_closures():
    try:
        return upcoming_closures()
    except Exception:
        return []


def get_rental_working_hours_summary_text():
    try:
        return get_working_hours_summary()
    except Exception:
        return ''
