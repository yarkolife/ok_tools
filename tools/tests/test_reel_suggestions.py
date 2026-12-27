"""Suggested parts and hooks for reels, prepared at night."""

from .test_reel_parts import ffmpeg
from .test_reels import _file
from .test_reels import _plan
from .test_reels import _post
from .test_reels import broadcast  # noqa: F401
from .test_reels import config  # noqa: F401
from .test_reels import staff  # noqa: F401
from .test_reels import video  # noqa: F401
from datetime import datetime
from datetime import time
from datetime import timedelta
from django.apps import apps as installed
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from licenses.models import License
from tools.models import Reel
from tools.models import ReelPreparation
from tools.models import ToolsConfig
from tools.services import jobs
from tools.services import okmq_reel
from tools.services import reel_search
from tools.services import reel_suggestions as night
from tools.services import reels
from unittest import mock
import pytest


pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        not (installed.is_installed('media_files') and installed.is_installed('planung')),
        reason='needs media_files and planung'),
]
SEEN = {'face': 1., 'bad': False, 'cut': False, 'motion': 5., 'picture': 'QUJD', 'loud': [1, 2]}
GIVEN = [{'zeile1': 'Wer backt hier?', 'zeile2': 'Backen in Musterdorf', 'quote': False, 'hook_type': 'frage'},
         {'zeile1': '„Der Teig lief davon“', 'zeile2': 'Backen in Musterdorf', 'quote': True, 'hook_type': 'emotion'}]


def say(start, *sentences, sure=-.2):
    """Words of invented sentences, two of them per second."""
    words = []
    for sentence in sentences:
        for word in sentence.split():
            words.append([round(start, 2), round(start + .4, 2), f' {word}', sure])
            start += .5
    return words


STORY = ('Meine Tante backte jeden Sonntag einen riesigen Kuchen für das ganze Dorf.',
         'Einmal rollte der Teig einfach die steile Treppe hinunter.')


@pytest.fixture(autouse=True)
def no_cache():
    """The list of premieres is kept for some minutes."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def switched_on(config):
    """Suggestions are prepared, and it is always night."""
    config.reel_suggestions_enabled = True
    config.reel_suggestions_from, config.reel_suggestions_until = time(0, 0), time(23, 59, 59, 999999)
    config.save()
    return config


def _quiet(_path, _start, seconds, strict=True):
    return [[50, 0]] * int(seconds)


def _plays(*spans):
    """A sound with music in these seconds; the later ones are louder."""
    def sound(_path, start, seconds, strict=True):
        return [next(([70 + first / 100, 4] for first, last in spans if first <= second < last), [55, 0])
                for second in range(int(start), int(start + seconds))]
    return sound


@pytest.fixture
def renderer():
    """The renderer with speech recognition and language model."""
    with mock.patch.object(okmq_reel, 'is_busy', return_value=False), mock.patch.object(okmq_reel, 'warmup'), \
            mock.patch.object(okmq_reel, 'start_speech', return_value='job1') as start, \
            mock.patch.object(okmq_reel, 'get_speech') as get, \
            mock.patch.object(okmq_reel, 'choose_parts', return_value=[1, 0]) as choose, \
            mock.patch.object(okmq_reel, 'hooks_for_part', return_value=GIVEN) as hooks, \
            mock.patch.object(okmq_reel, 'generate_hooks', return_value=[]) as plain, \
            mock.patch.object(reel_search, 'sound_of', side_effect=_quiet) as sound, \
            mock.patch.object(reel_search, 'begin', side_effect=lambda _path, second: second + .5), \
            mock.patch.object(reel_search, 'seen', return_value=SEEN) as seen:
        get.return_value = {'status': 'done', 'words': say(100, *STORY) + say(300, *STORY[::-1]), 'until': 600, 'last': True}
        yield mock.Mock(start=start, get=get, choose=choose, hooks=hooks, seen=seen, sound=sound, plain=plain)


def _wanted(*numbers):
    return mock.patch.object(night, 'coming', return_value=[(timezone.localdate(), number) for number in numbers])


def _done(license, video, **extra):
    return ReelPreparation.objects.create(**{**dict(
        license=license, status=ReelPreparation.DONE, video=video.pk, length=600, heard=True, finished_at=timezone.now(),
        words=say(100, *STORY), parts=[{'second': 99.9, 'end': 111, 'text': STORY[0], 'hooks': [], **SEEN}]), **extra})


# ----- what is said -----------------------------------------------------------

def test_a_part_begins_and_ends_with_a_sentence():
    words = say(98, 'und so weiter.') + say(100, *STORY) + say(111.5, 'Danach waren alle wieder ganz')

    found, = reel_search.candidates(words, 600)
    assert found['text'] == ' '.join(STORY)
    assert found['second'] == 99.9 and found['end'] == 110.4


def test_weak_and_doubtful_parts():
    formal = say(200, 'Herzlich willkommen und vielen Dank an alle, die heute wieder zu uns in das große Haus gekommen sind.', 'Guten Abend.')
    found = reel_search.candidates(say(100, *STORY) + formal, 600)
    assert found[0]['score'] > found[1]['score'] + 5
    assert reel_search.candidates(say(100, *STORY, sure=-1.5), 600) == []      # hardly understood
    assert reel_search.candidates(say(2, *STORY), 600) == []                   # the opening titles
    assert reel_search.candidates([], 600) == []


def test_a_part_does_not_end_with_a_bare_why():
    part, = reel_search.candidates(say(100, *STORY, 'Wirklich warum?'), 600)
    assert part['text'] == ' '.join(STORY)
    part, = reel_search.candidates(say(100, *STORY, 'Was sagte die Oma dazu?'), 600)
    assert part['text'].endswith('dazu?')


def test_words_understood_differently_the_second_time():
    text, again = 'Wo war denn die Musterdatanne? Der Baum ist da.', 'Wo war denn die Musterdorf-Tanne? Der Baum ist da.'
    doubt = reel_search.doubtful(text, again)
    assert doubt == ['musterdatanne']
    assert reel_search.doubtful(text, '') == []

    def leans(line, about=''):
        return reel_search.leans_on_doubt(line, doubt, again, about)

    assert leans('„Wo war denn die Musterdatanne?“') and leans('Alle suchen Musterdatannen')
    assert not leans('Wer hat die Tanne gefunden?') and not leans('Der Baum ist wieder da')
    assert not leans('Die Musterdatanne', about='Die Musterdatanne im Garten')


def test_short_words_names_and_quotations_are_compared_too():
    text, again = 'Das geht gleich ins Ohr. Wir fahren nach Mustarstadt, weisst du?', 'Das geht gleich im Tor. Wir fahren nach Mustarstadt, weiss ich.'
    about = 'Ein Ausflug nach Musterstadt'
    doubt = reel_search.doubtful(text, again, about)
    assert doubt == ['weisst', 'ohr', 'mustarstadt']
    assert reel_search.doubtful(text, '', about) == ['mustarstadt']
    assert reel_search.doubtful('Der Tag. Alle Musterstädter.', 'Der Tag. Alle Musterstädter.', about) == []

    def leans(line):
        return reel_search.leans_on_doubt(line, doubt, again, about)

    assert leans('Das Lied geht ins Ohr') and leans('Die Reise nach Mustarstadt')
    assert not leans('Die Reise nach Musterstadt') and not leans('Ohrringe auf dem Ausflug')
    assert leans('„Das geht gleich ins Ohr“ Ein Ausflug') and not leans('„Wir fahren nach“ Ein Ausflug')
    assert reel_search.leans_on_doubt('„Weiss du?“ Ein Ausflug', [], again, about)
    assert not reel_search.leans_on_doubt('„Weiss du?“ Ein Ausflug', [], '', about)


def test_hooks_with_a_doubtful_word_are_left_out(switched_on, broadcast, video, renderer):
    first = {'status': 'done', 'words': say(100, *STORY), 'until': 600, 'last': True}
    renderer.get.side_effect = [first, {'status': 'done', 'words': say(100, STORY[0], 'Einmal rollte der Zweig.')}]
    renderer.choose.return_value = [0]
    with _wanted(19082):
        night.work()
        night.work()
    part, = ReelPreparation.objects.get().parts
    assert 'teig' in part['doubt'] and 'kuchen' not in part['doubt']
    assert [hook['zeile1'] for hook in part['hooks']] == ['Wer backt hier?']


def test_parts_are_spread_over_the_broadcast():
    words = [word for number in range(60) for word in say(60 + number * 13, *STORY)]
    found = [one['second'] for one in reel_search.candidates(words, 900)]
    assert len(found) == reel_search.MOST
    assert min(then - now for now, then in zip(found, found[1:])) >= 25


# ----- what is shown, and the same place in another file ----------------------

@pytest.fixture(scope='module')
def film(tmp_path_factory):
    """40 seconds: dark at first, then a moving picture; a sound that changes all the time."""
    folder = tmp_path_factory.mktemp('film')
    sound = "0.6*sin(500*t)*abs(sin(1.7*t)*sin(0.61*t+1)*sin(3.1*t+2))"
    ffmpeg('-f', 'lavfi', '-i', 'color=black:s=640x360:r=25:d=16', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=25:d=24',
           '-f', 'lavfi', '-i', f'aevalsrc={sound}:s=48000:d=40', '-filter_complex', '[0][1]concat=n=2[v]',
           '-map', '[v]', '-map', '2:a', folder / 'old.mp4')
    ffmpeg('-f', 'lavfi', '-i', 'color=blue:s=640x360:r=25:d=14', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=mono:d=14',
           '-i', folder / 'old.mp4', '-filter_complex', '[0:v][1:a][2:v][2:a]concat=n=2:v=1:a=1[v][a]',
           '-map', '[v]', '-map', '[a]', folder / 'titled.mp4')
    return folder


def test_dark_and_still_pictures(film):
    dark, bright = (reel_search.seen(str(film / 'old.mp4'), second) for second in (0, 20))
    assert dark['bad'] and not bright['bad']
    assert reel_search.picture_of(bright)[:2] == b'\xff\xd8'
    assert len(bright['loud']) > 14 * reel_search.RATE


def test_the_place_is_found_again_behind_new_opening_titles(film):
    part = {'second': 20, 'loud': reel_search.loudness(str(film / 'old.mp4'), 20, 15)}
    assert reel_search.moved_by(str(film / 'titled.mp4'), part, [14.2, 0]) == pytest.approx(14, abs=.06)
    assert reel_search.moved_by(str(film / 'titled.mp4'), part, [3]) is None
    assert reel_search.moved_by(str(film / 'titled.mp4'), {'second': 20, 'loud': [5] * 700}, [14]) is None


# ----- which broadcasts ---------------------------------------------------------

def test_only_premieres_without_a_reel(config, broadcast, video):
    from contributions.models import Contribution
    from notifications import checks

    entry = {'number': 19082, 'date': timezone.localdate() + timedelta(days=3), 'title': '', 'start': '18:30'}
    with mock.patch.object(checks, '_own_planned_entries', return_value=([entry], {19082})):
        assert night.coming() == [(entry['date'], 19082)]
        cache.clear()
        Contribution.objects.create(
            license=broadcast, broadcast_date=timezone.make_aware(datetime(2026, 1, 1, 18)), live=False)
        assert night.coming() == []
        cache.clear()
        Contribution.objects.all().delete()
        _file(config, '19082_Reel_261113.mp4', number=19082, is_preview=True)
        assert night.coming() == []


def test_repeats_are_listed_and_prepared_only_if_wanted(switched_on, broadcast, video, staff, client):
    from contributions.models import Contribution
    from notifications import org

    License.objects.filter(pk=broadcast.pk).update(mediathek_url='https://media.example.org/w/1')
    plan = _plan(timezone.localdate() + timedelta(days=2), 19082)
    plan.json_plan = {**plan.json_plan, 'planned': True}
    plan.save()

    def listed():
        cache.clear()
        page = client.get(reverse('tools:reel_studio'))
        return [row['number'] for row in page.context['missing']]

    with mock.patch.object(org, 'own_license_numbers', return_value={19082}):
        assert listed() == [19082]
        Contribution.objects.create(
            license=broadcast, broadcast_date=timezone.make_aware(datetime(2026, 1, 1, 18)), live=False)
        assert reels.missing_numbers() == [19082] and listed() == []
        assert night.coming() == []
        ToolsConfig.objects.update(reel_repeats=True)
        assert listed() == [19082] and night.coming() == [(plan.datum, 19082)]
        License.objects.filter(pk=broadcast.pk).update(mediathek_url='')
        assert listed() == [] and night.coming() == []
        License.objects.filter(pk=broadcast.pk).update(mediathek_url='https://media.example.org/w/1')
        ToolsConfig.objects.update(reel_repeats=False)
        _done(broadcast, video)
        assert listed() == [19082]


def test_premieres_are_prepared_before_repeats(switched_on, db):
    from notifications import checks

    today = timezone.localdate()
    entries = [{'number': number, 'date': today + timedelta(days=days)} for number, days in ((1, 1), (2, 5), (3, 3))]
    ToolsConfig.objects.update(reel_repeats=True)
    with mock.patch.object(checks, '_own_planned_entries', return_value=(entries, {1, 2, 3})), \
            mock.patch.object(checks, '_reel_relevant_entries', side_effect=lambda found, scope: [
                one for one in found if scope != 'premieres' or one['number'] != 1]):
        assert [number for _day, number in night.coming()] == [3, 2, 1]


@pytest.mark.parametrize('state', [{'planned': True}, {'draft': True}, {'draft': True, 'planned': False}, {}])
def test_plans_that_are_still_drafts_count(switched_on, broadcast, video, staff, client, state):
    from notifications import org

    plan = _plan(timezone.localdate() + timedelta(days=2), 19082)
    plan.json_plan = {**plan.json_plan, **state}
    plan.save()
    with mock.patch.object(org, 'own_license_numbers', return_value={19082}):
        assert night.coming() == [(plan.datum, 19082)]
        # The notice about missing reels still waits for the approval.
        assert reels.missing_numbers() == ([19082] if state.get('planned') else [])
        _done(broadcast, video)
        row, = client.get(reverse('tools:reel_studio')).context['missing']
    assert (row['number'], row['ready']) == (19082, True)


def test_the_night_goes_over_midnight(config):
    def at(hour):
        moment = timezone.make_aware(datetime(2026, 12, 1, hour, 30))
        with mock.patch.object(timezone, 'localtime', return_value=moment):
            return night.is_night(config)

    assert [hour for hour in range(24) if at(hour)] == [0, 1, 2, 3, 19, 20, 21, 22, 23]


# ----- the work -------------------------------------------------------------------

def test_a_night_from_the_video_to_the_hooks(switched_on, broadcast, video, renderer):
    with _wanted(19082):
        assert night.work() == night.WAIT                  # the renderer listens
        one = ReelPreparation.objects.get()
        assert (one.status, one.speech_job) == ('working', 'job1')
        assert renderer.start.call_args.args == ('playout/19082_HoMe.mp4', 0, 600)
        assert night.work() == 'nothing'

    one.refresh_from_db()
    assert (one.status, one.errors, one.candidates) == ('done', 0, None)
    assert [part['second'] for part in one.parts] == [299.9, 99.9]      # as the model has chosen
    assert one.parts[0]['hooks'][0] == {'zeile1': 'Wer backt hier?', 'zeile2': 'Backen in Musterdorf', 'type': 'frage'}
    assert [call.args[3] for call in renderer.hooks.call_args_list] == [0, 1]
    # Nothing is done twice.
    with _wanted(19082):
        assert night.work() == 'nothing'
    assert [call.kwargs for call in renderer.start.call_args_list] == [{}, {'urgent': True}, {'urgent': True}]


def test_an_interrupted_night_goes_on_where_it_stopped(switched_on, broadcast, video, renderer):
    renderer.get.side_effect = [
        {'status': 'done', 'words': say(100, *STORY), 'until': 320, 'last': False},
        okmq_reel.OkmqUnknown('restarted'),
        {'status': 'done', 'words': [], 'until': 600, 'last': True},
        {'status': 'error'}]
    with _wanted(19082):
        for _minute in range(4):
            night.work()
    assert [call.args[1] for call in renderer.start.call_args_list][:3] == [0, 320, 320]
    assert ReelPreparation.objects.get().status == 'done'


def test_people_and_the_day_come_first(switched_on, broadcast, video, renderer):
    with _wanted(19082):
        reel = Reel.objects.create(license=broadcast, render_state=Reel.RENDERING, job_started_at=timezone.now())
        assert night.work() == 'people'
        reel.delete()
        with mock.patch.object(okmq_reel, 'is_busy', return_value=True):
            assert night.work() == 'people'
        with mock.patch.object(okmq_reel, 'is_busy', side_effect=okmq_reel.OkmqError('off')):
            assert night.work() == 'away'
        with mock.patch.object(night, 'is_night', return_value=False):
            assert night.work() == 'day'
        switched_on.reel_suggestions_enabled = False
        switched_on.save()
        assert night.work() == 'off'
    assert not ReelPreparation.objects.exists()


def test_three_failures_in_a_row(switched_on, broadcast, video, renderer):
    from notifications.models import NotificationEvent

    other = License.objects.create(
        profile=broadcast.profile, category=broadcast.category, number=19083, title='Andere', duration=timedelta(minutes=10),
        repetitions_allowed=True, media_authority_exchange_allowed=True, youth_protection_necessary=False,
        store_in_ok_media_library=True)
    _file(switched_on, '19083_Andere.mp4', number=19083, duration=timedelta(minutes=10))
    broken = okmq_reel.OkmqJobError('sound cannot be read')
    renderer.start.side_effect = lambda path, *rest, **options: 'job1' if '19083' in path else (_ for _ in ()).throw(broken)
    with _wanted(19082, 19083):
        night.work()
        night.work()
        assert ReelPreparation.objects.get(license=other).status == 'done'    # the others go on
        for _try in range(2):
            ReelPreparation.objects.filter(license=broadcast).update(retry_at=timezone.now())
            night.work()
    one = ReelPreparation.objects.get(license=broadcast)
    assert (one.status, one.errors, one.error) == ('failed', 3, 'sound cannot be read')
    event = NotificationEvent.objects.get(event_type='tools.reel_suggestions_failed')
    assert event.payload['number'] == 19082
    with _wanted(19082, 19083):
        night.work()
    one.refresh_from_db()
    assert one.errors == 3


def test_without_the_model_the_own_points_decide(switched_on, broadcast, video, renderer):
    renderer.choose.side_effect = renderer.hooks.side_effect = okmq_reel.OkmqError('no model')
    with _wanted(19082):
        for _try in range(12):
            ReelPreparation.objects.update(retry_at=None)
            night.work()
    one = ReelPreparation.objects.get()
    assert one.status == 'done'
    assert [part['hooks'] for part in one.parts] == [[], []]


def test_dark_parts_are_left_out(switched_on, broadcast, video, renderer):
    renderer.seen.side_effect = [{**SEEN, 'bad': True}, SEEN]
    renderer.choose.return_value = [0, 7]
    with _wanted(19082):
        night.work()
        night.work()
    assert len(renderer.choose.call_args.args[2]) == 1
    assert [part['second'] for part in ReelPreparation.objects.get().parts] == [299.9]


def test_too_little_speech(switched_on, broadcast, video, renderer):
    renderer.get.return_value = {'status': 'done', 'words': say(100, 'La la la.'), 'until': 600, 'last': True}
    with _wanted(19082):
        night.work()
        night.work()
    assert ReelPreparation.objects.get().status == 'empty'


# ----- music, dance, theatre ---------------------------------------------------------

def test_a_concert_gets_parts_with_music(switched_on, broadcast, video, renderer):
    renderer.get.return_value = {'status': 'done', 'words': say(100, 'La la la.'), 'until': 600, 'last': True}
    renderer.sound.side_effect = _plays((30, 200), (220, 540))
    with _wanted(19082):
        night.work()
        night.work()
    one = ReelPreparation.objects.get()
    assert (one.status, one.sound, one.candidates) == ('done', [], None)
    assert len(one.parts) == 5 and all(part['music'] and part['text'] == '' for part in one.parts)
    assert all(part['end'] - part['second'] == 15 and part['second'] % 1 == .5 for part in one.parts)
    # The model does not choose among sounds. It writes hooks once, and nobody says the sentence of a quotation.
    assert not renderer.choose.called and renderer.hooks.call_count == 1
    assert broadcast.description in renderer.hooks.call_args.args[2]
    assert [hook['zeile1'] for part in one.parts for hook in part['hooks']] == ['Wer backt hier?'] * 5


def _concert(renderer):
    renderer.get.return_value = {'status': 'done', 'words': [], 'until': 600, 'last': True}
    renderer.sound.side_effect = _plays((30, 200), (220, 540))
    with _wanted(19082):
        for _minute in range(5):
            night.work()
            ReelPreparation.objects.update(retry_at=None)
    return ReelPreparation.objects.get()


def test_a_short_description_gives_hooks_all_the_same(switched_on, broadcast, video, renderer):
    renderer.hooks.return_value = []
    renderer.plain.side_effect = lambda _title, hook_type, **_more: [
        {'zeile1': f'{hook_type} {number}', 'zeile2': 'Backen'} for number in range(2)]
    parts = _concert(renderer).parts
    assert renderer.plain.call_count == 3                       # written once for all parts
    assert [(hook['type'], hook['zeile1']) for hook in parts[0]['hooks'][:4]] == [
        ('emotion', 'emotion 0'), ('sachlich', 'sachlich 0'), ('frage', 'frage 0'), ('emotion', 'emotion 1')]
    assert len({part['hooks'][0]['zeile1'] for part in parts}) == 5


def test_enough_hooks_need_no_others(switched_on, broadcast, video, renderer):
    renderer.hooks.return_value = [{**GIVEN[0], 'zeile1': f'Was backt Haus {number}?'} for number in range(3)]
    assert len(_concert(renderer).parts[0]['hooks']) == 3 and not renderer.plain.called


def test_parts_with_music_stay_without_hooks_if_nothing_writes_them(switched_on, broadcast, video, renderer):
    renderer.hooks.return_value = []
    renderer.plain.side_effect = okmq_reel.OkmqError('no model')
    one = _concert(renderer)
    assert (one.status, one.parts[0]['hooks']) == ('done', [])


def test_words_and_music_share_the_places(switched_on, broadcast, video, renderer):
    renderer.sound.side_effect = _plays((30, 90), (130, 280), (330, 540))
    with _wanted(19082):
        night.work()
        night.work()
    parts = ReelPreparation.objects.get().parts
    assert [part['music'] for part in parts] == [True] * 3 + [False] * 2
    assert renderer.choose.call_args.args[3] == 2


def test_a_little_music_changes_nothing(switched_on, broadcast, video, renderer):
    renderer.sound.side_effect = _plays((30, 90))
    with _wanted(19082):
        night.work()
        night.work()
    assert [part['music'] for part in ReelPreparation.objects.get().parts] == [False, False]


def test_a_song_is_not_quoted_but_somebody_talking_to_music_is():
    sound = _plays((0, 600))('', 0, 600)
    slow = [[100 + number * 1.2, 101 + number * 1.2, word, -.2] for number, word in enumerate(
        ' Der Teig rollt leise durch die Nacht und lacht.'.replace(' ', '| ').split('|')[1:])]
    part = {'second': 99.9, 'end': 111.}
    assert reel_search.is_sung(part, sound, slow)
    talk = [[100 + number * .4, 100.3 + number * .4, ' Wort', -.2] for number in range(30)]
    assert not reel_search.is_sung(part, sound, talk)
    assert not reel_search.is_sung(part, _quiet('', 0, 600), slow) and not reel_search.is_sung(part, [], slow)


def test_a_video_whose_sound_ends_early(switched_on, broadcast, video, renderer):
    renderer.sound.side_effect = lambda *_args, **_more: []
    with _wanted(19082):
        night.work()
        night.work()
    assert ReelPreparation.objects.get().status == 'done'


def test_a_sound_that_cannot_be_read_costs_only_the_music(switched_on, broadcast, video, renderer):
    def broken(_path, _start, seconds, strict=True):
        if strict:
            raise night.PartError('broken')
        return []
    renderer.sound.side_effect = broken
    with _wanted(19082):
        for _minute in range(4):
            night.work()
            ReelPreparation.objects.update(retry_at=None)
    one = ReelPreparation.objects.get()
    assert (one.status, len(one.parts)) == ('done', 2)


def test_the_sound_is_never_longer_than_the_video(switched_on, broadcast, video, renderer):
    type(video).objects.filter(pk=video.pk).update(duration=timedelta(seconds=650))
    one = ReelPreparation.objects.create(license=broadcast, status='working', heard=True, video=video.pk, length=650)
    renderer.sound.side_effect = lambda *_args, **_more: [[50, 0]] * 600
    for expected in (600, 650):
        night._step(one)
        assert len(one.sound) == expected


def test_five_parts_even_if_the_model_names_more(switched_on, broadcast, video, renderer):
    renderer.get.return_value['words'] = [word for start in range(40, 520, 60) for word in say(start, *STORY)]
    renderer.choose.return_value = list(range(8))
    with _wanted(19082):
        night.work()
        night.work()
    assert len(ReelPreparation.objects.get().parts) == 5


def test_music_at_the_very_end_counts_and_its_begin_may_move():
    sound = [[70, 4] if 78 <= second < 97 else [30, 0] for second in range(100)]
    _share, found = reel_search.music(sound, [], 100)
    assert found and all(78 <= part['second'] and part['end'] + 2 <= 97 for part in found)


def test_music_without_talk_beside_it_is_better():
    sound = [[70, 4]] * 300
    talk = [[second + part, second + part + .4, ' Wort', -.2] for second in range(100, 105) for part in (0, .5)]
    _share, found = reel_search.music(sound, talk, 300)
    assert len(found) > 5
    # Nobody talks in a part or right before it.
    assert all(part['end'] <= 100 or part['second'] - 3 >= 105 for part in found)


def test_sound_that_begins_later_stays_in_its_place(tmp_path):
    ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=20', '-itsoffset', '10', '-f', 'lavfi', '-i', 'sine=500:d=10',
           '-map', '0:v', '-map', '1:a', tmp_path / 'late.mp4')
    loud = [one[0] for one in reel_search.sound_of(str(tmp_path / 'late.mp4'), 0, 20)]
    assert len(loud) == 20 and max(loud[:9]) < 10 < min(loud[11:19])
    ffmpeg('-i', tmp_path / 'late.mp4', '-an', '-c', 'copy', tmp_path / 'mute.mp4')
    assert reel_search.sound_of(str(tmp_path / 'mute.mp4'), 0, 20) == []
    (tmp_path / 'broken.mp4').write_bytes(b'nothing')
    with pytest.raises(night.PartError):
        reel_search.sound_of(str(tmp_path / 'broken.mp4'), 0, 20)
    assert reel_search.sound_of(str(tmp_path / 'broken.mp4'), 0, 20, strict=False) == []


def test_a_preparation_begun_before_the_update_goes_on(switched_on, broadcast, video, renderer):
    old = {key: value for key, value in SEEN.items() if key != 'motion'}
    ReelPreparation.objects.create(
        license=broadcast, status='working', heard=True, video=video.pk, length=600, until=600, words=say(100, *STORY),
        candidates=[{'second': 99.9, 'end': 111, 'text': STORY[0], 'score': 5, **old}])
    with _wanted(19082):
        night.work()
    one = ReelPreparation.objects.get()
    assert one.status == 'done' and not renderer.sound.called


def test_tones_talk_and_applause_sound_different(tmp_path):
    chord = '+'.join(f'0.1*sin({number}*2*PI*t)' for number in (262, 330, 392, 523, 660))
    # Syllables: a tone that moves all the time, with pauses.
    voice = '0.5*sin(2*PI*(200*t+40*sin(3*t)*sin(7*t)))*gt(sin(2*PI*3*t),0)'
    for name, source in (('chord', f'aevalsrc={chord}:s=44100:d=20'), ('voice', f"aevalsrc='{voice}':s=44100:d=20"),
                         ('applause', 'anoisesrc=d=20:c=white:a=0.3:r=44100')):
        ffmpeg('-f', 'lavfi', '-i', source, tmp_path / f'{name}.wav')
    found = {name: [music for _loud, music in reel_search.sound_of(str(tmp_path / f'{name}.wav'), 0, 20)][2:-2]
             for name in ('chord', 'voice', 'applause')}
    assert min(found['chord']) > reel_search.MUSIC > max(found['voice'] + found['applause'])


def test_a_part_begins_where_it_gets_loud(tmp_path):
    ffmpeg('-f', 'lavfi', '-i', "aevalsrc='0.5*sin(1500*t)*gt(t,10.4)+0.002*sin(900*t)':s=44100:d=20", tmp_path / 'one.wav')
    assert reel_search.begin(str(tmp_path / 'one.wav'), 10) == pytest.approx(10.3, abs=.03)
    assert reel_search.begin(str(tmp_path / 'one.wav'), 14) == 14


def test_a_video_replaced_in_the_middle_is_listened_to_again(switched_on, broadcast, video, renderer):
    renderer.get.return_value = {'status': 'done', 'words': say(100, *STORY), 'until': 320, 'last': False}
    with _wanted(19082):
        night.work()
        type(video).objects.filter(pk=video.pk).update(duration=timedelta(minutes=11))
        night.work()
    one = ReelPreparation.objects.get()
    assert (one.words, one.until, one.length, one.status) == ([], 0, 660, 'working')


# ----- the page ---------------------------------------------------------------------

def _state(client):
    return client.get(reverse('tools:api_reel', args=[19082])).json()['suggestions']


def test_nothing_is_shown_where_it_is_switched_off(broadcast, video, staff, client):
    assert _state(client) is None
    assert 'Reel' in client.get(reverse('tools:reel_edit', args=[19082])).content.decode()


def test_what_the_page_shows(switched_on, broadcast, video, staff, client):
    with _wanted(19082):
        assert _state(client)['status'] == 'waiting'
    with _wanted():
        assert _state(client)['status'] == ''
    _done(broadcast, video)
    found = _state(client)
    assert (found['status'], found['video'], found['moved']) == ('done', video.pk, False)
    assert found['parts'] == [{'second': 99.9, 'end': 111, 'text': STORY[0], 'face': 1., 'hooks': [], 'doubt': None, 'music': None}]
    picture = client.get(reverse('tools:api_reel_suggestions', args=[19082]), {'part': 0})
    assert picture.content == b'ABC'
    assert client.get(reverse('tools:api_reel_suggestions', args=[19082]), {'part': 1}).status_code == 404
    with mock.patch.object(reels, 'missing_numbers', return_value=[19082]):
        row, = client.get(reverse('tools:reel_studio')).context['missing']
    assert row['ready'] is True


def test_safari_gets_the_part_in_ranges(switched_on, broadcast, video, staff, client, tmp_path):
    from tools.services import reel_parts

    file = tmp_path / 'part.mp4'
    file.write_bytes(b'0123456789')
    with mock.patch.object(reel_parts, 'part_of', return_value=(file, {})):
        answer = client.get(
            reverse('tools:api_reel_part', args=[19082]), {'video': video.pk, 'second': 5}, HTTP_RANGE='bytes=0-1')
    assert (answer.status_code, answer['Content-Range'], answer['Content-Type']) == (206, 'bytes 0-1/10', 'video/mp4')


def test_only_staff(switched_on, broadcast, video, client, user):
    _done(broadcast, video)
    client.force_login(user)
    assert client.get(reverse('tools:api_reel_suggestions', args=[19082]), {'part': 0}).status_code == 403


def test_asking_for_a_broadcast(switched_on, broadcast, video, staff, client):
    day = timezone.localdate() + timedelta(days=40)
    _plan(day, 19082)
    assert _post(client, 'api_reel_suggestions', broadcast, action='again').json()['suggestions']['status'] == 'waiting'
    one = ReelPreparation.objects.get()
    assert one.day == day
    ReelPreparation.objects.update(status='working')
    assert _post(client, 'api_reel_suggestions', broadcast, action='again').status_code == 400
    ReelPreparation.objects.update(status='failed')
    assert _post(client, 'api_reel_suggestions', broadcast, action='again').status_code == 200
    assert ReelPreparation.objects.get().pk != one.pk


def test_a_replaced_video(switched_on, broadcast, video, staff, client):
    one = _done(broadcast, video)
    type(video).objects.filter(pk=video.pk).update(duration=timedelta(seconds=614))
    assert _state(client)['moved'] is True
    with mock.patch.object(reel_search, 'moved_by', return_value=14.02) as search:
        found = _post(client, 'api_reel_suggestions', broadcast, action='fit').json()['suggestions']
    assert search.call_args.args[2] == [14, 0]
    assert (found['moved'], found['doubtful'], found['parts'][0]['second']) == (False, False, 113.92)
    one.refresh_from_db()
    assert one.words[0][0] == 114.02 and one.length == 614

    type(video).objects.filter(pk=video.pk).update(duration=timedelta(seconds=500))
    with mock.patch.object(reel_search, 'moved_by', return_value=None):
        found = _post(client, 'api_reel_suggestions', broadcast, action='fit').json()['suggestions']
    assert (found['moved'], found['doubtful'], found['parts'][0]['second']) == (False, True, 113.92)


def test_the_page_of_the_jobs(switched_on, broadcast, video, staff):
    one = _done(broadcast, video, status='working', until=300, finished_at=None)
    job, = jobs.find(jobs.OPEN, staff)
    assert (job.kind, job.group, job.percent, job.can_cancel) == ('suggestions', 'reel', 50, False)
    ReelPreparation.objects.filter(pk=one.pk).update(status='failed', error='x', finished_at=timezone.now())
    assert jobs.find(jobs.OPEN, staff) == jobs.find(jobs.ATTENTION, staff) == []
    assert jobs.find(jobs.READY, staff)[0].state == jobs.FAILED


def test_what_was_said_is_forgotten(switched_on, broadcast, video):
    one = _done(broadcast, video)
    today = timezone.localdate()
    ReelPreparation.objects.update(created_at=timezone.now() - timedelta(days=60))
    plan = _plan(today - timedelta(days=10), 19082)
    assert night.forget_old() == 0
    plan.datum = today - timedelta(days=40)
    plan.save()
    assert night.forget_old() == 1
    assert not ReelPreparation.objects.filter(pk=one.pk).exists()


def test_the_task_follows_the_setting(switched_on):
    from django_celery_beat.models import PeriodicTask

    task = PeriodicTask.objects.filter(task=switched_on.REEL_SUGGESTIONS_TASK_NAME)
    assert task.get().enabled
    switched_on.reel_suggestions_enabled = False
    switched_on.save()
    assert not task.get().enabled


# --- by day -----------------------------------------------------------------

@pytest.fixture
def by_day(switched_on):
    """It is never night."""
    switched_on.reel_suggestions_from = switched_on.reel_suggestions_until = time(0, 0)
    switched_on.save()
    with mock.patch('tools.tasks.prepare_reel_suggestions.delay') as start, mock.patch.object(night.time, 'sleep'):
        yield start


def _until_finished():
    for _round in range(20):
        if night.work() == 'day':
            break


def test_prepared_at_once_by_day(by_day, broadcast, video, renderer, staff, client):
    client.force_login(staff)
    with _wanted(broadcast.number, 4711):
        assert night.work() == 'day' and not ReelPreparation.objects.exists()
        answer = _post(client, 'api_reel_suggestions', broadcast, action='now').json()['suggestions']
        assert answer['now'] and answer['status'] == 'waiting' and answer['minutes'] >= 6
        by_day.assert_called_once_with()
        assert [(job.number, job.state) for job in jobs.find(jobs.OPEN, staff)] == [(broadcast.number, jobs.WAITING)]
        _until_finished()
    one = ReelPreparation.objects.get()
    assert one.status == ReelPreparation.DONE and len(one.parts) == 2
    # Somebody waits, so the quick model answers.
    assert renderer.choose.call_args.kwargs['night'] is False
    assert {call.kwargs['night'] for call in renderer.hooks.call_args_list} == {False}


def test_by_day_people_still_come_first(by_day, broadcast, video, renderer):
    night.ask_for(broadcast, at_once=True)
    Reel.objects.create(license=broadcast, render_state=Reel.RENDERING, job_started_at=timezone.now())
    assert night.work() == 'people'
    assert not renderer.start.called


def test_at_once_goes_on_with_what_the_night_began(by_day, broadcast, video, renderer):
    ReelPreparation.objects.create(
        license=broadcast, status=ReelPreparation.WORKING, video=video.pk, length=reels.seconds_of(video),
        heard=True, words=say(100, *STORY) + say(300, *STORY[::-1]), retry_at=timezone.now() + timedelta(hours=1))
    assert night.work() == 'day'
    night.ask_for(broadcast, at_once=True)
    _until_finished()
    assert ReelPreparation.objects.get().status == ReelPreparation.DONE
    assert all(call.kwargs.get('urgent') for call in renderer.start.call_args_list)     # nothing whole again


def test_newer_suggestions_than_the_page_shows_stay(by_day, broadcast, video, staff, client):
    one = _done(broadcast, video, finished_at=timezone.now())
    client.force_login(staff)
    made = _state(client)['made']
    answer = _post(client, 'api_reel_suggestions', broadcast, action='now', made='').json()['suggestions']
    assert answer['status'] == 'done' and ReelPreparation.objects.get().pk == one.pk
    answer = _post(client, 'api_reel_suggestions', broadcast, action='now', made=made).json()['suggestions']
    assert answer['status'] == 'waiting' and answer['now']


def test_a_renderer_that_forgets_its_jobs_does_not_hold_up_others(by_day, broadcast, video, renderer):
    renderer.get.side_effect = okmq_reel.OkmqUnknown('unknown job')
    night.ask_for(broadcast, at_once=True)
    _until_finished()
    assert ReelPreparation.objects.get().status == ReelPreparation.FAILED


def test_an_error_after_it_became_urgent_is_tried_again_soon(switched_on, broadcast, video):
    old = ReelPreparation.objects.create(license=broadcast, status=ReelPreparation.WORKING)
    ReelPreparation.objects.update(at_once=True)
    night._failed(old, 'x')
    assert old.retry_at < timezone.now() + timedelta(minutes=4)


def test_at_once_comes_before_the_next_premiere(switched_on, broadcast, video, renderer):
    other = License.objects.exclude(pk=broadcast.pk).first() or License.objects.create(
        title='Früher (Demo)', profile=broadcast.profile, category=broadcast.category, duration=broadcast.duration)
    ReelPreparation.objects.create(license=other, status=ReelPreparation.WORKING, day=timezone.localdate())
    mine = ReelPreparation.objects.create(license=broadcast, at_once=True)
    assert night._next().pk == mine.pk


# --- hooks for a part of one's own ------------------------------------------

def _draft(license, second=100.):
    return Reel.objects.create(license=license, hooks_token='t', hooks_started_at=timezone.now(), settings={
        'start': {'mode': 'manual', 'second': second}, 'hook_type': 'kontrast'})


def _made(reel):
    with mock.patch.object(okmq_reel, 'generate_hooks', return_value=[{'zeile1': 'Nach Titel', 'zeile2': 'Backen'}]) as plain:
        reels.make_hooks(reel.pk, 't')
    reel.refresh_from_db()
    assert not reel.hooks_token
    return plain


def test_hooks_from_what_is_said(switched_on, broadcast, video, renderer, staff, client):
    # A quotation stays only if it was really heard.
    renderer.hooks.return_value = [*GIVEN, {**GIVEN[1], 'zeile1': '„Einmal rollte der Teig“'}]
    reel = _draft(broadcast)
    assert not _made(reel).called
    assert reel.hooks_type == '' and [hook['type'] for hook in reel.hooks] == ['frage', 'emotion']
    assert reel.hooks[1]['zeile1'] == '„Einmal rollte der Teig“'
    assert {(hook['second'], hook['source']) for hook in reel.hooks} == {(100., video.pk)}
    path, start, length = renderer.start.call_args.args
    assert (start, length) == (97, 21) and renderer.start.call_args.kwargs == {'urgent': True}
    assert renderer.hooks.call_args.args[2] == ' '.join(STORY) and renderer.hooks.call_args.kwargs == {'night': False}
    client.force_login(staff)
    state = client.get(reverse('tools:api_reel', args=[broadcast.number])).json()
    assert state['hooksListen'] and state['hooks'][0]['second'] == 100.


def test_a_cut_sentence_is_marked():
    words = say(98, *STORY)
    assert night._inside(words, 100).startswith('…')
    assert night._inside(say(100, *STORY, *STORY), 100).endswith('…')
    assert night._inside(say(100, *STORY), 100) == ' '.join(STORY)
    assert night._inside(say(100, 'Nur drei Wörter.'), 100) == ''


def test_words_of_the_night_show_the_doubtful_ones(switched_on, broadcast, video, renderer):
    ReelPreparation.objects.create(
        license=broadcast, status=ReelPreparation.DONE, video=video.pk, length=reels.seconds_of(video), heard=True,
        words=say(100, *STORY))
    renderer.get.return_value['words'] = say(
        100, STORY[0], 'Einmal rollte der Teich einfach die steile Treppe hinunter.')
    renderer.hooks.return_value = [
        {'zeile1': 'Warum rollte der Teich?', 'zeile2': 'Backen in Musterdorf', 'hook_type': 'frage'}, GIVEN[0]]
    reel = _draft(broadcast)
    _made(reel)
    assert [hook['zeile1'] for hook in reel.hooks] == ['Wer backt hier?']


@pytest.mark.parametrize('answer', [
    {'status': 'done', 'words': []}, {'status': 'error', 'error': 'no sound'}, okmq_reel.OkmqUnknown('old renderer')])
def test_without_speech_title_and_description_are_left(switched_on, broadcast, video, renderer, answer):
    renderer.get.side_effect = [answer] if isinstance(answer, Exception) else None
    renderer.get.return_value = answer
    reel = _draft(broadcast)
    assert _made(reel).called
    assert reel.hooks_type == 'kontrast' and reel.hooks == [{'zeile1': 'Nach Titel', 'zeile2': 'Backen'}]


def test_no_usable_hook_is_said(switched_on, broadcast, video, renderer):
    renderer.hooks.return_value = []
    reel = _draft(broadcast)
    with pytest.raises(reels.ReelError):
        reels.make_hooks(reel.pk, 't')
    reel.refresh_from_db()
    assert reel.hooks_error and not reel.hooks_token


def test_nothing_is_listened_to_where_it_is_switched_off(config, broadcast, video, renderer):
    assert _made(_draft(broadcast)).called
    assert not renderer.start.called
