from .models import License
from .models import YouthProtectionCategory
from .widgets import TagsInputWidget
from crispy_forms.helper import FormHelper
from crispy_forms.layout import HTML
from crispy_forms.layout import Field
from crispy_forms.layout import Layout
from crispy_forms.layout import Submit
from datetime import timedelta
from django import forms
from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.utils.translation import gettext_lazy as _
from ok_tools.admin_base import FILTER_INPUT_CLASS
import logging
import re


class BooleanSelectOnly(forms.Select):
    """Select widget with only Yes/No options (no Unknown) for user forms."""
    
    def __init__(self, attrs=None):
        choices = [
            ('', _('Please select')),
            ('1', _('Yes')),
            ('0', _('No')),
        ]
        super().__init__(attrs, choices=choices)
    
    def value_from_datadict(self, data, files, name):
        """Convert form value to boolean or None."""
        value = data.get(name)
        if value == '1':
            return True
        elif value == '0':
            return False
        return None
    
    def get_context(self, name, value, attrs):
        """Override to properly convert boolean values for display."""
        # Convert True/False to '1'/'0' for proper selection in the widget
        if value is True:
            value = '1'
        elif value is False:
            value = '0'
        elif value is None:
            value = ''
        return super().get_context(name, value, attrs)


logger = logging.getLogger('django')


class SuggestedDateTimeField(forms.SplitDateTimeField):
    """Broadcast date and time as two inputs.

    The form used a single date input, so the time of a live broadcast was
    never asked for and every suggested date was stored at 00:00. The time
    may stay empty for normal licenses (then 00:00 as before); live
    broadcasts require both, see ``CreateLicenseForm.clean``.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault('required', False)
        super().__init__(
            require_all_fields=False,
            widget=forms.SplitDateTimeWidget(
                date_attrs={'type': 'date'},
                time_attrs={'type': 'time'},
                date_format='%Y-%m-%d',
                time_format='%H:%M',
            ),
            **kwargs,
        )
        for field in self.fields:
            field.required = False

    def compress(self, data_list):
        from django.forms.utils import from_current_timezone
        import datetime as dt

        day, moment = (list(data_list or []) + [None, None])[:2]
        if day in self.empty_values:
            if moment not in self.empty_values:
                raise forms.ValidationError(self.error_messages['invalid_date'], code='invalid_date')
            return None
        if moment in self.empty_values:
            moment = dt.time.min
        return from_current_timezone(dt.datetime.combine(day, moment))


class CreateLicenseForm(forms.ModelForm):
    """Form to create a license."""

    suggested_date = SuggestedDateTimeField(label=_('Suggested broadcast date'))

    class Meta:
        """The okuser field is not visible for the user."""

        model = License
        # Fields of the staff and of other modules: left in, a user could set
        # them with a forged request, and saving would empty them because the
        # page does not show them.
        exclude = (
            'profile', 'confirmed', 'confirmed_at', 'confirmed_by', 'number',
            'created_at', 'infoblock', 'external_production', 'internal_note',
            'legacy_number', 'mediathek_url', 'mediathek_url_updated_at',
        )
        widgets = {
            'repetitions_allowed': BooleanSelectOnly(attrs={'id': 'id_repetitions_allowed', 'required': True}),
            'store_in_ok_media_library': BooleanSelectOnly(attrs={'id': 'id_store_in_ok_media_library', 'required': True}),
            'media_authority_exchange_allowed': BooleanSelectOnly(attrs={'id': 'id_media_authority_exchange_allowed', 'required': True}),
            'media_authority_exchange_allowed_other_states': BooleanSelectOnly(attrs={'id': 'id_media_authority_exchange_allowed_other_states', 'required': True}),
            'youth_protection_necessary': BooleanSelectOnly(attrs={'id': 'id_youth_protection_necessary', 'required': True}),
            'youth_protection_category': forms.Select(attrs={'id': 'id_youth_protection_category'}),
            'duration': forms.widgets.TimeInput,
            'further_persons': forms.Textarea(attrs={'style': 'max-height: 4em'}),
            'tags': TagsInputWidget(),
            'signature_svg': forms.HiddenInput(),
            'signature_points': forms.HiddenInput(),
            'signature_metadata': forms.HiddenInput(),
            'signature_method': forms.HiddenInput(),
            'signature_signed_at': forms.HiddenInput(),
        }

    def is_valid(self) -> bool:
        """If the LR is a screen_board, duration is not required."""
        if self.data.get('is_screen_board'):
            # it's a screen board, we are fine
            return super().is_valid()

        # When is_live is checked, the dependent fields are disabled in the
        # browser and therefore not submitted with the POST.  The model's
        # save() already auto-sets them to False, so skip validation here.
        is_live = self.data.get('is_live') in ('on', 'true', 'True', True, '1')

        # Validate required boolean fields (must be Yes or No, not empty)
        boolean_fields = [
            'repetitions_allowed',
            'store_in_ok_media_library',
            'media_authority_exchange_allowed',
            'media_authority_exchange_allowed_other_states',
            'youth_protection_necessary',
        ]
        
        for field_name in boolean_fields:
            if is_live and field_name in (
                'repetitions_allowed',
                'store_in_ok_media_library',
                'media_authority_exchange_allowed',
                'media_authority_exchange_allowed_other_states',
            ):
                continue
            value = self.data.get(field_name)
            if not value or value == '':
                self.add_error(
                    field_name,
                    _('This field is required. Please select Yes or No.')
                )

        # Convert youth_protection to boolean
        youth_protection_value = self.data.get('youth_protection_necessary')
        youth_protection = youth_protection_value in ['true', 'True', 'Ja', True, '1'] or str(youth_protection_value) == '1'
        if youth_protection:  # If youth protection is necessary
            youth_category = self.data.get('youth_protection_category')
            if youth_category == YouthProtectionCategory.NONE:
                self.add_error(
                    'youth_protection_category',
                    _('If youth protection is necessary, you have to choose a youth protection category.')
                )

        # Validate duration format
        duration = self.data.get('duration') or ""
        hh_mm_ss = r'\d{2}:\d{2}:\d{2}'
        mm_ss = r'\d{2}:\d{2}'
        if (not re.fullmatch(hh_mm_ss, duration) and
                not re.fullmatch(mm_ss, duration)):
            # duration format is not valid
            self.add_error(
                'duration',
                _('Invalid format. Please use the format hh:mm:ss or mm:ss.')
            )
            return super().is_valid() and False  # to collect further errors

        times = duration.split(':')
        if re.fullmatch(hh_mm_ss, duration):
            datetime = timedelta(
                hours=int(times[0]),
                minutes=int(times[1]),
                seconds=int(times[2])
            )
        else:
            assert re.fullmatch(mm_ss, duration)
            datetime = timedelta(
                minutes=int(times[0]),
                seconds=int(times[1]),
            )

        if not datetime:
            # the duration format is valid but duration is 0
            self.add_error('duration', _('The duration field is required.'))
            return super().is_valid and False  # to collect further errors

        # Video upload is now handled separately after license creation
        # No validation needed here
        
        return super().is_valid()



    def clean(self):
        """A live broadcast needs the day and the time it goes on air."""
        cleaned = super().clean()
        if cleaned.get('is_live') and 'suggested_date' in self.fields:
            day = (self.data.get('suggested_date_0') or '').strip()
            moment = (self.data.get('suggested_date_1') or '').strip()
            if not day or not moment:
                self.add_error('suggested_date', _(
                    'A live broadcast needs the broadcast date and time.'))
        return cleaned

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Video upload is now handled separately after license creation
        # No need to add video_file field here
        
        # Make boolean fields required for user forms
        self.fields['repetitions_allowed'].required = True
        self.fields['store_in_ok_media_library'].required = True
        self.fields['media_authority_exchange_allowed'].required = True
        self.fields['media_authority_exchange_allowed_other_states'].required = True
        self.fields['youth_protection_necessary'].required = True
        
        self.helper = FormHelper()
        layout_fields = [
            'title',
            'subtitle',
            'description',
            'further_persons',
            'category',
            'tags',
            HTML(_screen_board_js()),
            Field('is_screen_board', onclick="showDuration()"),
            'is_live',
            'duration',
            'suggested_date',
            'repetitions_allowed',
            'media_authority_exchange_allowed',
            'media_authority_exchange_allowed_other_states',
            'youth_protection_necessary',
            'youth_protection_category',
            'store_in_ok_media_library',
        ]
        
        layout_fields.append(Submit('save', _('Save')))
        self.helper.layout = Layout(*layout_fields)


class LicenseChangeForm(forms.ModelForm):
    """What the owner of a confirmed license may ask the staff to change."""

    CHOICES = (
        'repetitions_allowed', 'media_authority_exchange_allowed',
        'media_authority_exchange_allowed_other_states', 'store_in_ok_media_library',
        'youth_protection_necessary')

    suggested_date = SuggestedDateTimeField(label=_('Suggested broadcast date'))
    reason = forms.CharField(
        label=_('Why should this be changed?'), max_length=1000,
        help_text=_('For example: wrong title, someone is missing.'),
        widget=forms.Textarea(attrs={'rows': 3}))

    class Meta:
        model = License
        fields = (
            'title', 'subtitle', 'description', 'further_persons', 'category', 'tags',
            'suggested_date', 'repetitions_allowed', 'media_authority_exchange_allowed',
            'media_authority_exchange_allowed_other_states', 'store_in_ok_media_library',
            'youth_protection_necessary', 'youth_protection_category')
        widgets = {
            **{name: BooleanSelectOnly() for name in (
                'repetitions_allowed', 'media_authority_exchange_allowed',
                'media_authority_exchange_allowed_other_states',
                'store_in_ok_media_library', 'youth_protection_necessary')},
            'description': forms.Textarea(attrs={'rows': 5}),
            'further_persons': forms.Textarea(attrs={'rows': 2}),
            'tags': TagsInputWidget(),
        }

    def __init__(self, *args, usable, **kwargs):
        """``usable``: names of the fields this license has (see its handler)."""
        super().__init__(*args, **kwargs)
        for name in set(self.Meta.fields) - set(usable):
            del self.fields[name]
        for name, field in self.fields.items():
            select = isinstance(field.widget, forms.Select)
            field.widget.attrs['class'] = 'form-select' if select else 'form-control'
            if name in self.CHOICES:
                field.required = True

    def _post_clean(self):
        """The model rules need the whole license; only wishes are stored here."""

    def clean(self):
        """Every permission is answered, the category fits to youth protection."""
        cleaned = super().clean()
        for name in self.CHOICES:
            if name in self.fields and cleaned.get(name) is None and name not in self.errors:
                self.add_error(name, _('This field is required. Please select Yes or No.'))
        none = YouthProtectionCategory.NONE
        if cleaned.get('youth_protection_necessary'):
            if cleaned.get('youth_protection_category') == none:
                self.add_error('youth_protection_category', _(
                    'If youth protection is necessary, you have to choose a youth protection category.'))
        elif 'youth_protection_category' in self.fields:
            # the page hides the category then
            self.errors.pop('youth_protection_category', None)
            cleaned['youth_protection_category'] = (
                none if self.initial.get('youth_protection_category') else None)
        return cleaned


def _screen_board_js() -> str:
    return '''
        <script>
        function showDuration() {
            element = document.getElementById('div_id_duration')
            if (!document.getElementById("id_is_screen_board").checked){
                element.style.display = "initial"
            } else {
                element.style.display = "none"
            }
            // document.getElementById().remove()
        }
        window.onload = function(){ showDuration() }
        </script>
        <style>

            #div_id_youth_protection_category .asteriskField {
        display: none;
        }
        </style>

   '''


class RangeNumericForm(forms.Form):
    """A form for the numeric filter."""

    name = None

    def __init__(self, *args, **kwargs):
        """Initialize the form."""
        self.name = kwargs.pop('name')
        super().__init__(*args, **kwargs)

        self.fields[self.name + '_from'] = forms.FloatField(
            label='', required=False,
            widget=forms.NumberInput(attrs={'placeholder': _('From'), 'class': FILTER_INPUT_CLASS})
        )
        self.fields[self.name + '_to'] = forms.FloatField(
            label='', required=False,
            widget=forms.NumberInput(attrs={'placeholder': _('To'), 'class': FILTER_INPUT_CLASS})
        )


class RangeIntegerForm(forms.Form):
    """A form for a non-negative integer range filter."""

    name = None

    def __init__(self, *args, **kwargs):
        """Initialize the form."""
        self.name = kwargs.pop('name')
        super().__init__(*args, **kwargs)

        self.fields[self.name + '_from'] = forms.IntegerField(
            label='',
            min_value=0,
            required=False,
            widget=forms.NumberInput(attrs={
                'min': 0,
                'placeholder': _('From'),
                'class': FILTER_INPUT_CLASS,
            }),
        )
        self.fields[self.name + '_to'] = forms.IntegerField(
            label='',
            min_value=0,
            required=False,
            widget=forms.NumberInput(attrs={
                'min': 0,
                'placeholder': _('To'),
                'class': FILTER_INPUT_CLASS,
            }),
        )


class ImportJSONForm(forms.Form):
    """Form for importing License from JSON file."""

    json_file = forms.FileField(
        label=_('JSON File'),
        help_text=_('Upload a JSON file with license data'),
        required=True,
    )


class MediathekRescanPeriodForm(forms.Form):
    """Admin form to trigger mediathek link rescan for a period."""

    date_from = forms.DateField(
        label=_('Date from'),
        required=True,
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    date_to = forms.DateField(
        label=_('Date to'),
        required=True,
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    only_store_in_ok_media_library = forms.BooleanField(
        label=_('Only licenses stored in OK media library'),
        required=False,
        initial=True,
        help_text=_('If enabled, include only licenses with “Store in OK media library” set to Yes.'),
    )

    def clean(self):
        """Validate period boundaries."""
        cleaned_data = super().clean()
        date_from = cleaned_data.get('date_from')
        date_to = cleaned_data.get('date_to')

        if date_from and date_to and date_from > date_to:
            raise forms.ValidationError(
                _('Date from must be earlier than or equal to Date to.')
            )

        return cleaned_data
