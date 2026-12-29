from . import accounts
from .models import Profile
from crispy_forms.bootstrap import FormActions
from crispy_forms.helper import FormHelper
from crispy_forms.layout import HTML
from crispy_forms.layout import ButtonHolder
from crispy_forms.layout import Layout
from crispy_forms.layout import Submit
from django import forms
from django.conf import settings
from django.contrib.auth import forms as auth_forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import _unicode_ci_compare
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
import logging
import re


logger = logging.getLogger('django')

# German phone number regex pattern
# Allows: +49, 0049, or 0 prefix; spaces, dashes, dots; area codes and numbers
PHONE_NUMBER_PATTERN = re.compile(
    r'^(\+49|0049|0)?[\s\-\.]?'
    r'(\(?\d{2,5}\)?[\s\-\.]?)'
    r'\d{3,}[\s\-\.]?\d*$'
)

def validate_phone_number(value: str, field_name: str) -> str:
    """Validate German phone number format."""
    if not value:
        return value
    # Remove all non-digit characters except + for validation
    cleaned = re.sub(r'[^\d+]', '', value)
    # Check if it matches basic German phone patterns
    if not (cleaned.startswith('+49') or cleaned.startswith('0049') or cleaned.startswith('0')):
        raise forms.ValidationError(
            _('Enter a valid phone number starting with +49, 0049, or 0.')
        )
    # Check length (German numbers are typically 10-12 digits including area code)
    digits_only = re.sub(r'\D', '', value)
    if len(digits_only) < 8 or len(digits_only) > 15:
        raise forms.ValidationError(
            _('Enter a valid phone number with 8-15 digits.')
        )
    return value


class UserDataForm(forms.ModelForm):
    """Form to display user data which maybe can be changed by user."""

    email = forms.EmailField(label=_('Email address'))

    class Meta:
        """
        Excluded fields.

        The fields verified, okuser and media_authority are not shown to the
        user.
        """

        model = Profile
        exclude = (
            'verified',
            'okuser',
            'media_authority',
            'created_at',
            'member',
            # Marks set by the staff
            'global_producer',
            'rental_only',
            'comment',
            'ausweisnummer',  # Admin-only field
            'phone_data_sharing_allowed',  # Admin-only field
            'email_data_sharing_allowed',  # Admin-only field
        )

    def clean_email(self):
        """New addresses are stored in lower case."""
        return self.cleaned_data['email'].lower()

    def clean_phone_number(self):
        """Validate phone number format."""
        value = self.cleaned_data.get('phone_number')
        return validate_phone_number(value, 'phone_number')

    def clean_mobile_number(self):
        """Validate mobile number format."""
        value = self.cleaned_data.get('mobile_number')
        return validate_phone_number(value, 'mobile_number')

    def clean_instagram(self):
        """Store the username without @."""
        return (self.cleaned_data.get('instagram') or '').strip().lstrip('@')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.layout = Layout(
            'email',
            'first_name',
            'last_name',
            'gender',
            'phone_number',
            'mobile_number',
            'instagram',
            'birthday',
            'street',
            'house_number',
            'zipcode',
            'city',
            HTML('''
                 {{% if user.profile.verified %}}
                 <p>
                    {}
                 </p>
                 {{% endif %}}
                 '''.format(_('Your profile is already verified. To change '
                              'further data please contact an employee.'))
                 ),
            FormActions(
                Submit('submit', _('Submit changes')),
                HTML("""
                     {% load i18n %}
                     <a class="btn btn-outline-primary"
                     href="{% url 'registration:print_registration' %}">
                        {%translate 'Print registration form'%}
                     </a>
                     """
                     )
            )
        )


class OwnDataForm(UserDataForm):
    """The own data; a new e-mail address needs the password."""

    current_password = forms.CharField(
        label=_('Current password'), required=False, strip=False,
        help_text=_('Only needed for a new e-mail address.'),
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'})
    )

    def __init__(self, *args, user, **kwargs):
        """Remember whose data these are."""
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        """Whoever finds an open browser must not take over the account."""
        data = super().clean()
        if ('email' in self.changed_data and 'email' not in self.errors
                and not self.user.check_password(data.get('current_password', ''))):
            self.add_error('current_password', _(
                'Please enter your current password to change the e-mail address.'))
        return data


class ProfileChangeForm(UserDataForm):
    """What the owner of a verified profile may ask the staff to change."""

    birthday = forms.DateField(
        label=_('Birthday'),
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
    )
    reason = forms.CharField(
        label=_('Why should this be changed?'), max_length=1000,
        help_text=_('For example: moved, married, typing error.'),
        widget=forms.Textarea(attrs={'rows': 3})
    )

    class Meta(UserDataForm.Meta):
        exclude = None
        fields = ('first_name', 'last_name', 'gender', 'birthday', 'street',
                  'house_number', 'zipcode', 'city')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            select = isinstance(field.widget, forms.Select)
            field.widget.attrs['class'] = 'form-select' if select else 'form-control'


class ProfileForm(forms.ModelForm):
    """Form to register a profile."""

    email = forms.EmailField(label=_('Email address'))
    privacy_agreement = forms.BooleanField(
        label=_('I have read the privacy agreement and accept it.')
    )
    usage_agreement = forms.BooleanField(
        label=_('I have read the usage agreement and accept it.')
    )
    birthday = forms.DateField(
        label=_('Birthday'),
        widget=forms.DateInput(attrs={"type": "date"})
    )

    class Meta:
        """General data about the user, stored in the profile."""

        model = Profile
        fields = ('first_name', 'last_name', 'gender', 'phone_number',
                  'mobile_number', 'street', 'house_number',
                  'zipcode', 'city')

    def clean_email(self):
        """New addresses are stored in lower case."""
        return self.cleaned_data['email'].lower()

    def clean_phone_number(self):
        """Validate phone number format."""
        value = self.cleaned_data.get('phone_number')
        return validate_phone_number(value, 'phone_number')

    def clean_mobile_number(self):
        """Validate mobile number format."""
        value = self.cleaned_data.get('mobile_number')
        return validate_phone_number(value, 'mobile_number')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_id = 'id-registerForm'
        self.helper.form_method = 'post'

        self.helper.form_class = 'form-horizontal'

        self.helper.layout = Layout(
            'email',
            'first_name',
            'last_name',
            'gender',
            'phone_number',
            'mobile_number',
            'birthday',
            'street',
            'house_number',
            'zipcode',
            'city',
            HTML(_privacy_policy()),
            'privacy_agreement',
            HTML(_usage_policy()),
            'usage_agreement',

            ButtonHolder(
                Submit('submit', _('Register')),
            )
        )


def _privacy_policy() -> str:
    return '''
    <p> {}
        <a href="{}" target="_blank">{}</a>
    </p>
    '''.format(
        _('Please accept our '),
        reverse_lazy('privacy_policy'),
        _('privacy policy')
    )


def _usage_policy() -> str:
    return '''
    <p> {}
        <a href="{}" target="_blank">{}</a>
    </p>
    '''.format(
        _('Please accept our '),
        getattr(settings, 'OK_WEBSITE', 'https://okmq.de') + '/images/Formulare/Nutzungsordnung.pdf',
        _('usage policy')
    )


class PasswordResetForm(auth_forms.PasswordResetForm):
    """Modified form to add first_name to sended mail."""

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        """Send the mail including the first name of the user."""
        user = context['user']
        try:
            first_name = Profile.objects.get(okuser=user).first_name
        except Profile.DoesNotExist:
            logger.warning('Profile for user %s does not exist.', user.pk)
            first_name = None

        context['first_name'] = ' '+first_name if first_name else ''

        super().send_mail(
            subject_template_name,
            email_template_name,
            context,
            from_email,
            to_email,
            html_email_template_name)

    # overwrite so also user that do not have password yet can reset password
    # copied from https://github.com/django/django/blob/d4c5d2b52c897ccc07f04482d3f42f976a79223c/django/contrib/auth/forms.py#L286  # noqa E501
    def get_users(self, email):
        """Given an email, return matching user(s) who should receive a reset.

        This allows subclasses to more easily customize the default policies
        that prevent inactive users and users with unusable passwords from
        resetting their password.

        Of two accounts that differ only in upper and lower case the best
        match gets the mail.
        """
        UserModel = get_user_model()
        email_field_name = UserModel.get_email_field_name()
        return [
            u
            for u in accounts.find_all(email, is_active=True)
            if _unicode_ci_compare(email, getattr(u, email_field_name))
        ][:1]
