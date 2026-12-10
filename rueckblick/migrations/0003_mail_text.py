"""The whole mail becomes editable; an extra paragraph already set is kept in it."""

from django.db import migrations, models


def keep_extra_paragraph(apps, schema_editor):
    """Put a stored extra paragraph into the standard text, where the mail showed it."""
    Config = apps.get_model('rueckblick', 'RueckblickConfig')
    for config in Config.objects.exclude(mail_text=''):
        from rueckblick.services.mail import standard_body

        head, sep, rest = standard_body().partition('\n\n')
        first, sep2, tail = rest.partition('\n\n')
        config.mail_body = f'{head}\n\n{first}\n\n{config.mail_text.strip()}\n\n{tail}'
        config.save(update_fields=['mail_body'])


class Migration(migrations.Migration):

    dependencies = [
        ('rueckblick', '0002_kanal_rueckblick'),
    ]

    operations = [
        migrations.AddField(
            model_name='rueckblickconfig',
            name='mail_subject',
            field=models.CharField(blank=True, help_text='Empty: the standard subject. Placeholders as in the text.', max_length=200, verbose_name='Subject of the mail'),
        ),
        migrations.AddField(
            model_name='rueckblickconfig',
            name='mail_body',
            field=models.TextField(blank=True, help_text='The whole mail, freely editable; links may be written into it. Placeholders: {name} first name, {year}, {organization}, {story_url} 9:16 for the phone, {wide_url} 16:9, {zip_url} all cards as ZIP, {page_url} page with format choice. At least one of the links must stay in. Empty: the standard text.', verbose_name='Text of the mail'),
        ),
        migrations.RunPython(keep_extra_paragraph, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='rueckblickconfig',
            name='mail_text',
        ),
    ]
