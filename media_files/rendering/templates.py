"""Template rendering for overlay text."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Dict

from licenses.models import License
from django.utils.translation import gettext as _


@dataclass(frozen=True)
class TemplateContext:
    """Context used for rendering text templates."""

    license: License
    profile_display: str
    media_authority_name: str
    media_authority_full_name: str
    license_created_year: int
    labels: Dict[str, str]
    # Optional custom overlay texts that override license values
    custom_title: str | None = None
    custom_subtitle: str | None = None
    custom_broadcast: str | None = None
    custom_authority: str | None = None


def build_template_context(
    license_obj: License,
    custom_title: str | None = None,
    custom_subtitle: str | None = None,
    custom_broadcast: str | None = None,
    custom_authority: str | None = None,
) -> TemplateContext:
    """Build a template context from a License instance.
    
    Args:
        license_obj: License instance
        custom_title: Optional custom title text to override license.title
        custom_subtitle: Optional custom subtitle text to override license.subtitle
        custom_broadcast: Optional custom broadcast responsibility text
        custom_authority: Optional custom media authority text
    """
    from django.conf import settings
    
    profile = license_obj.profile
    media_authority = getattr(profile, "media_authority", None)
    authority_name = getattr(media_authority, "name", "") or ""
    authority_full_name = getattr(media_authority, "full_name", "") or ""
    
    # Get organization name from settings (fallback only if profile has no media_authority)
    organization_name = getattr(settings, 'OK_NAME', 'Offener Kanal Merseburg-Querfurt e.V.')
    
    # Use profile's media authority full_name (Vollständiger Name) if available,
    # otherwise use profile's media authority name (Bürgermedium), 
    # fallback to organization name only if no media_authority exists
    final_full_name = authority_full_name or authority_name or organization_name

    return TemplateContext(
        license=license_obj,
        profile_display=str(profile),
        media_authority_name=authority_name,
        media_authority_full_name=final_full_name,  # Use profile's media authority full_name (Bürgermedium Vollständiger Name)
        license_created_year=int(license_obj.created_at.year),
        labels={
            # Keep msgids in English (project rule) and rely on locale .po for output language.
            "broadcast_responsibility": _('Broadcast responsibility'),
        },
        custom_title=custom_title,
        custom_subtitle=custom_subtitle,
        custom_broadcast=custom_broadcast,
        custom_authority=custom_authority,
    )


def _clean_text_for_ffmpeg(text: str) -> str:
    """Clean text to remove characters that FFmpeg cannot render properly."""
    if not text:
        return ""
    # Normalize Unicode (NFD -> NFC) to combine diacritics properly
    text = unicodedata.normalize('NFC', text)
    # Remove invisible/control characters (but keep newlines and tabs for now)
    text = re.sub(r'[\x00-\x08\x0B-\x0C\x0E-\x1F\x7F-\x9F]', '', text)
    # Remove zero-width characters
    text = re.sub(r'[\u200B-\u200D\uFEFF]', '', text)
    # Remove other problematic formatting characters
    text = re.sub(r'[\u2000-\u200F\u2028-\u202F\u205F-\u206F]', '', text)
    # Keep most printable Unicode characters, but remove private use and specials
    # This is more permissive - we'll let FFmpeg/font handle what it can
    text = re.sub(r'[\uE000-\uF8FF\uFFF0-\uFFFF]', '', text)  # Private use and specials
    return text.strip()
