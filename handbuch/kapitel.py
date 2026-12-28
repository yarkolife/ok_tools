"""The chapters of the manual.

Every chapter is a Markdown file in ``handbuch/inhalt/<slug>.md`` (see
``handbuch/render.py`` for the extras it may use) and is listed here with the
OK-Tools version and the date it was last checked against. When a described
page changes, the chapter is updated and its ``version`` and ``stand`` are
raised in the same commit, so readers always see how current the text is.
A chapter written for an older minor version than the installed one says so.

``pfade`` lists the files and folders of the pages a chapter describes.
``python handbuch/aktualitaet.py`` lists commits that touched them after the
chapter's ``stand``; with ``--staged`` (pre-commit hook) it warns when they are
changed without the chapter. Keep this file free of Django calls at import
time in the ``KAPITEL`` literal: the script reads it without Django.

A chapter is only offered when the modules it describes are installed (a
module switched off in the environment is not in ``INSTALLED_APPS``).
"""

from dataclasses import dataclass
from dataclasses import field
from datetime import date
from django.apps import apps
from ok_tools.version import VERSION
from ok_tools.version import version_tuple
from typing import Optional
from typing import Tuple


@dataclass(frozen=True)
class Kapitel:
    """One chapter of the manual."""

    slug: str
    title: str
    summary: str
    version: str
    stand: date
    icon: str = 'menu_book'
    requires: Tuple[str, ...] = field(default_factory=tuple)
    pfade: Tuple[str, ...] = field(default_factory=tuple)

    def available(self) -> bool:
        return all(apps.is_installed(app) for app in self.requires)

    @property
    def older_than_installed(self) -> bool:
        """Written for an older minor version than the one running."""
        return version_tuple(self.version)[:2] < version_tuple(VERSION)[:2]


KAPITEL: Tuple[Kapitel, ...] = (
    Kapitel(
        slug='inventar-und-ausleihe',
        title='Inventar und Ausleihe',
        summary=(
            'Vom neuen Gerät bis zur Rückgabe: inventarisieren, Standort und '
            'Eigentümer festlegen, Etikett drucken und aufkleben, ausleihen '
            '(geführt oder mit dem Scanner) und zurücknehmen.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='inventory_2',
        requires=('inventory', 'rental'),
        pfade=(
            'inventory/admin.py',
            'inventory/forms.py',
            'inventory/templates/',
            'rental/admin.py',
            'rental/forms.py',
            'rental/views.py',
            'rental/label_layout.py',
            'rental/templates/rental/',
            'rental/static/rental/js/',
            'rental/static/rental/css/',
            'rental/locale/',
        ),
    ),
    Kapitel(
        slug='beitraege',
        title='Posts für Instagram, Facebook, Website und Mastodon',
        summary=(
            'Einen Post mit Fotos am Handy schreiben, prüfen und freigeben: '
            'eine Freigabe veröffentlicht ihn auf Instagram, Facebook und der '
            'Website, jeweils mit eigenem Text.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='campaign',
        requires=('beitraege',),
        pfade=(
            'beitraege/admin.py',
            'beitraege/by_hand.py',
            'beitraege/forms.py',
            'beitraege/static/',
            'beitraege/mitteilungen.py',
            'beitraege/push_kinds.py',
            'beitraege/push_reels.py',
            'beitraege/pwa.py',
            'beitraege/views.py',
            'beitraege/workflow.py',
            'beitraege/templates/',
            'beitraege/locale/',
        ),
    ),
    Kapitel(
        slug='jahresrueckblick',
        title='Jahresrückblick',
        summary=(
            'Zum Jahresende für alle mit Sendungen im Programm: Karten mit den '
            'eigenen Zahlen als Bild für Storys und YouTube, erstellt und per '
            'E-Mail verschickt mit zwei Knöpfen; dazu das Jahr des ganzen Kanals.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='auto_awesome',
        requires=('rueckblick',),
        pfade=(
            'rueckblick/',
        ),
    ),
    Kapitel(
        slug='diashow',
        title='Diashow',
        summary=(
            'Aus Bildern und Musik ein Video machen: Diashow anlegen, Bilder aus '
            'der gemeinsamen Bibliothek übernehmen, Dauer, Musik und Gestaltung '
            'einstellen, Vorschau ansehen, kopieren und vor dem Aufräumen schützen.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='slideshow',
        requires=('tools',),
        pfade=(
            'tools/editor_api.py',
            'tools/library_api.py',
            'tools/static/tools/slideshow_editor.css',
            'tools/static/tools/slideshow_editor.js',
            'tools/templates/tools/_slideshow_actions.html',
            'tools/templates/tools/slideshow_creator.html',
            'tools/templates/tools/slideshow_detail.html',
            'tools/templates/tools/slideshow_list.html',
        ),
    ),
    Kapitel(
        slug='sendefaehige-videos',
        title='Sendefähige Videos',
        summary=(
            'Was „Nicht sendefähig“ und „Hinweis“ im Sendeplan bedeuten und wie '
            'aus einem unpassenden Video oder fehlerhaftem Ton mit einem Knopf eine '
            'passende Version wird.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='fact_check',
        requires=('media_files', 'planung'),
        pfade=(
            'media_files/broadcast_check.py',
            'media_files/sound_check.py',
            'media_files/convert.py',
            'ok_tools/static/ok_tools/js/broadcast_check.js',
        ),
    ),
    Kapitel(
        slug='texteinblendungen',
        title='Texteinblendungen',
        summary=(
            'Titel, Sendeverantwortung und Sender an Anfang und Ende eines Videos '
            'einblenden, mit Vorlagen, Vor- und Abspann, auch für mehrere Videos.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='title',
        requires=('tools', 'media_files'),
        pfade=(
            'tools/titles_api.py',
            'tools/title_sets_api.py',
            'tools/services/titles.py',
            'tools/services/title_clips.py',
            'tools/services/title_frames.py',
            'tools/static/tools/titles_editor.js',
            'tools/templates/tools/titles_editor.html',
            'tools/templates/tools/titles_select.html',
            'tools/templates/tools/titles_batch.html',
        ),
    ),
    Kapitel(
        slug='reel-studio',
        title='Reel-Studio',
        summary=(
            'Aus einer Sendung ein kurzes Hochkant-Video machen: Entwurf, Hook, '
            'Ausschnitt, neu erstellen und die vorige Version zurückholen.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='smart_display',
        requires=('tools', 'media_files'),
        pfade=(
            'tools/reels_api.py',
            'tools/services/reel_parts.py',
            'tools/services/reel_suggestions.py',
            'tools/services/reels.py',
            'beitraege/reels.py',
            'beitraege/static/beitraege/reel_teil.js',
            'beitraege/templates/beitraege/reel.html',
            'beitraege/templates/beitraege/reels.html',
            'tools/static/tools/reel_ask.js',
            'tools/static/tools/reel_part.js',
            'tools/static/tools/reel_studio.js',
            'tools/static/tools/reel_suggest.js',
            'tools/templates/tools/reel_list.html',
            'tools/templates/tools/reel_rows.html',
            'tools/templates/tools/reel_studio.html',
        ),
    ),
    Kapitel(
        slug='auftraege',
        title='Aufträge',
        summary=(
            'Woran der Server im Hintergrund arbeitet: warten, wiederholen, '
            'abbrechen und was bei Fehlern zu tun ist.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='checklist',
        requires=('tools',),
        pfade=(
            'tools/jobs_api.py',
            'tools/services/jobs.py',
            'tools/static/tools/jobs.js',
            'tools/templates/tools/jobs.html',
            'tools/templates/tools/jobs_row.html',
            'tools/templates/tools/jobs_rows.html',
        ),
    ),
    Kapitel(
        slug='aenderungsantraege',
        title='Änderungsanträge',
        summary=(
            'Nutzer beantragen Änderungen an bestätigten Profilen und genehmigten '
            'Freistellungen: prüfen, annehmen oder ablehnen.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='edit_note',
        pfade=(
            'licenses/change_requests.py',
            'licenses/templates/licenses/change_request.html',
            'registration/change_requests.py',
            'registration/templates/admin/registration/changerequest/decide.html',
            'registration/templates/registration/_change_request_state.html',
            'registration/templates/registration/change_request.html',
        ),
    ),
    Kapitel(
        slug='einstellungen',
        title='Einstellungen für Administratoren',
        summary=(
            'Alle Einstellungen im Browser: Konfigurationsseite, jedes Formular '
            'Feld für Feld, Benachrichtigungen, Stammdaten, periodische Aufgaben '
            'und was nur in der .env eingestellt wird.'
        ),
        version='4.128.0',
        stand=date(2026, 12, 28),
        icon='settings',
        pfade=(
            'ok_tools/admin.py',
            'ok_tools/admin_secrets.py',
            'ok_tools/templates/admin/configuration_index.html',
            'registration/admin.py',
            'rental/admin.py',
            'inventory/admin.py',
            'licenses/admin.py',
            'media_files/admin.py',
            'planung/admin.py',
            'austausch/admin.py',
            'tools/admin.py',
            'notifications/admin.py',
            'notifications/templates/admin/notifications/settings.html',
            'updates/views.py',
            'updates/templates/updates/page.html',
            'rueckblick/admin.py',
        ),
    ),
)


def available_chapters():
    """Chapters whose modules are installed here."""
    return [kapitel for kapitel in KAPITEL if kapitel.available()]


def get_chapter(slug: str) -> Optional[Kapitel]:
    """The chapter with this slug, if it exists and is available."""
    return next((k for k in available_chapters() if k.slug == slug), None)
