"""Pictures users uploaded for their screen boards, for the slideshow library.

Users upload them in the portal to Nextcloud; as soon as one was downloaded
to the server, a copy appears in the folder "From users". The licenses app is
optional for the tools, so only its keys are stored and what is shown about a
license is always looked up.
"""

from PIL import Image
from PIL import ImageOps
from django.apps import apps
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from pathlib import Path
from tools.models import LibraryFolder
from tools.models import SlideshowMedia
from tools.models import UserPicture
import io
import logging


logger = logging.getLogger('django')

CONFIRMED, UNCONFIRMED, DELETED = 'confirmed', 'unconfirmed', 'deleted'


def is_available() -> bool:
    """Whether users can upload pictures at all."""
    return bool(settings.NEXTCLOUD_ENABLED) and apps.is_installed('licenses')


def _content(path: Path) -> tuple[bytes, str]:
    """Content and extension for the copy; other formats become a JPG.

    Raises an error if the file is no complete picture.
    """
    with Image.open(path) as image:
        image.load()
        if image.format in ('JPEG', 'MPO', 'PNG'):
            return path.read_bytes(), '.png' if image.format == 'PNG' else '.jpg'
        picture = ImageOps.exif_transpose(image).convert('RGBA')
    flat = Image.new('RGB', picture.size, 'white')
    flat.paste(picture, mask=picture)
    data = io.BytesIO()
    flat.save(data, 'JPEG', quality=95)
    return data.getvalue(), '.jpg'


@transaction.atomic
def add(video, path, again: bool = False) -> SlideshowMedia | None:
    """Copy a downloaded picture into the library, once for every upload.

    A copy the staff deleted comes back only with ``again``. Returns the new
    library entry, or None if there is nothing to add.
    """
    path = Path(path)
    license = video.license
    known = {'license': license.pk, 'number': license.number or 0, 'title': str(license)[:255]}
    picture, created = UserPicture.objects.get_or_create(nextcloud_file=video.pk, defaults=known)
    # Two downloads of the same file wait for each other here.
    picture = UserPicture.objects.select_for_update(of=('self',)).get(pk=picture.pk)
    if picture.media_id or not created and not again:
        return None
    content, extension = _content(path)
    picture.media = SlideshowMedia.objects.create(
        file=ContentFile(content, name=path.stem[:60] + extension),
        name=f"{known['number']} {known['title']}".strip()[:255],
        is_library=True, folder=LibraryFolder.for_users())
    for name, value in known.items():
        setattr(picture, name, value)
    picture.save()
    logger.info('Added the picture of license %s to the slideshow library', picture.number)
    return picture.media


def license_info(media_ids=None) -> dict[int, dict]:
    """Number, title, author and state of the license, by library entry."""
    if not apps.is_installed('licenses'):
        return {}
    pictures = UserPicture.objects.exclude(media=None)
    if media_ids is not None:
        pictures = pictures.filter(media__in=media_ids)
    pictures = list(pictures)
    licenses = apps.get_model('licenses', 'License').objects.select_related('profile').in_bulk(
        [picture.license for picture in pictures])
    result = {}
    for picture in pictures:
        license = licenses.get(picture.license)
        profile = license.profile if license else None
        result[picture.media_id] = {
            'number': license.number if license else picture.number,
            'title': str(license) if license else picture.title,
            'author': f'{profile.first_name or ""} {profile.last_name or ""}'.strip() if profile else '',
            'state': DELETED if license is None else CONFIRMED if license.confirmed else UNCONFIRMED,
        }
    return result
