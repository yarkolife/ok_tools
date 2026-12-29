from . import accounts
from . import change_requests
from .email import send_auth_mail
from .forms import OwnDataForm
from .forms import PasswordResetForm
from .forms import ProfileChangeForm
from .forms import ProfileForm
from .forms import UserDataForm
from .legal_texts import render_legal_text
from .models import OrganizationConfig
from .models import Profile
from .print import generate_registration_form
from . import context_processors as registration_context_processors
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import generic
from ok_tools.client_ip import client_ip
from ok_tools.rate_limit import exceeded
from typing import Tuple
from pathlib import Path
import django.contrib.auth.forms
import django.http as http
import logging
import os


User = get_user_model()

logger = logging.getLogger('django')

# Per hour; a school class registers from one address.
REGISTRATIONS_PER_IP = 60
RESETS_PER_IP = 60
RESETS_PER_ADDRESS = 5
TOO_MANY = _('Too many attempts. Please try again later.')


def _get_user_and_profile(request) -> Tuple[User, Profile] | Tuple[User, None]:
    user = request.user
    try:
        profile = user.profile
    except User.profile.RelatedObjectDoesNotExist:
        profile = None

    return (user, profile)


def _validation_errors(request, template_name, form, context=None) -> http.HttpResponse:
    error_list = [error for errors in form.errors.values() for error in errors]
    logging.error('Received invalid form')
    messages.error(request, "\n\n".join(error_list))
    return render(request, template_name, {"form": form, **(context or {})})


def _no_profile_error(request) -> http.HttpResponseRedirect:
    message = _('There is no profile for %(user)s') % {'user': request.user}
    logger.error('There is no profile for user %s', request.user.pk)
    messages.error(request, message)
    return http.HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))


def _get_initial_data(user: User, profile: Profile) -> dict:

    if not profile:
        return {}

    # fill form with user data
    initial_data = {}
    for field in UserDataForm().fields:
        if hasattr(profile, field):
            initial_data[field] = getattr(profile, field)
        else:
            assert hasattr(user, field)
            initial_data[field] = getattr(user, field)

    return initial_data


@method_decorator(login_required, name='dispatch')
class PrintRegistrationView(generic.View):
    """
    View with the users data.

    The data is not editable and used to automatically fill out the
    registration form.
    """

    template_name = 'registration/print_registration.html'

    def get(self, request):
        """
        Handle get requests.

        Create a form with the users data.
        """
        user, profile = _get_user_and_profile(request)

        if not profile:
            return _no_profile_error(request)

        initial_data = _get_initial_data(user, profile)
        form = UserDataForm(initial_data)

        return render(
            request,
            self.template_name,
            {'form': form, 'user': user}
        )


@method_decorator(login_required, name='dispatch')
class RegistrationFilledFormFile(generic.View):
    """View to deliver a filled registration form."""

    def get(self, request):
        """Handle the get request and return the form file (PDF or text)."""
        user, profile = _get_user_and_profile(request)

        if not profile:
            return _no_profile_error(request)

        # Check form type from settings
        form_type = getattr(settings, 'REGISTRATION_FORM_TYPE', 'PDF').upper()
        
        if form_type == 'HTML':
            from .print import generate_registration_form_html
            return generate_registration_form_html(user, profile)
        elif form_type == 'TEXT':
            from .print import generate_registration_form_text
            return generate_registration_form_text(user, profile)
        else:
            # Default to PDF
            return generate_registration_form(user, profile)


class RegistrationPlainFormFile(generic.View):
    """View to deliver a plain registration form."""

    def get(self, request):
        """Handle the get request and return the form file."""
        # Check form type from settings
        form_type = getattr(settings, 'REGISTRATION_FORM_TYPE', 'PDF').upper()
        
        if form_type == 'HTML':
            # Return empty HTML template
            from django.template.loader import render_to_string
            context = {
                'first_name': '',
                'last_name': '',
                'street': '',
                'zip_city': '',
                'phone_private': '',
                'phone_service': '',
                'email': '',
                'ausweisnr': '',
                'birthday': '',
                'media_authority_name': 'Offenen Kanals Magdeburg',
                'city': '',
                'date': '',
            }
            html_content = render_to_string('registration/nutzerkartei_form.html', context)
            return http.HttpResponse(html_content, content_type='text/html; charset=utf-8')
        else:
            # Use PDF template from settings
            pdf_filename = str(getattr(settings, 'REGISTRATION_FORM_PDF', 'Nutzerkartei.pdf'))
            template_pdf = Path(settings.BASE_DIR) / 'files' / pdf_filename
            
            if not template_pdf.is_file():
                raise FileNotFoundError(f'PDF template not found: {template_pdf}')
            
            return http.FileResponse(
                open(template_pdf, 'rb'),
                filename=str(_('registration_form.pdf'))
            )


class PrivacyPolicyView(generic.TemplateView):
    """Display privacy policy from OrganizationConfig with fallback file."""

    template_name = 'privacy_policy.html'

    def get_context_data(self, **kwargs):
        """Add rendered privacy policy HTML when custom text is configured."""
        context = super().get_context_data(**kwargs)
        config = OrganizationConfig.get_config()
        custom_privacy_text = (config.datenschutz or '').strip()

        if custom_privacy_text:
            template_context = registration_context_processors.context(self.request)
            context['privacy_policy_html'] = render_legal_text(custom_privacy_text, template_context)

        return context


@method_decorator(login_required, name='dispatch')
class EditProfileView(generic.View):
    """View so the user can edit his/her profile."""

    template_name = 'registration/edit_profile.html'
    # A verified user changes only these; the staff checked the rest.
    ALWAYS_WRITABLE = ('phone_number', 'mobile_number', 'instagram')

    def _lock_verified(self, form, profile):
        """Fields of a verified profile keep their value, whatever was sent."""
        if not profile.verified:
            return
        del form.fields['current_password']
        for name, field in form.fields.items():
            if name not in self.ALWAYS_WRITABLE:
                # a field can not be required and disabled
                field.disabled = True
                field.required = False

    def get(self, request):
        """
        Handle get requests.

        Create form with user data and writeable fields depending on the users
        verification.
        """
        user, profile = _get_user_and_profile(request)
        initial_data = _get_initial_data(user, profile)

        if not profile:
            return _no_profile_error(request)

        form = OwnDataForm(initial_data, initial=initial_data, user=user)

        # Add Bootstrap classes to form fields
        for field_name, field in form.fields.items():
            if hasattr(field.widget, 'attrs'):
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs.update({'class': 'form-select'})
                else:
                    field.widget.attrs.update({'class': 'form-control'})

        self._lock_verified(form, profile)

        return render(
            request,
            self.template_name,
            {'form': form, 'user': user, **change_requests.state(profile)}
        )

    def post(self, request):
        """Submit changes of the users data."""
        user, profile = _get_user_and_profile(request)
        initial_data = _get_initial_data(user, profile)

        assert 'submit' in request.POST
        assert profile

        form = OwnDataForm(request.POST, initial=initial_data, user=user)
        self._lock_verified(form, profile)

        # Add Bootstrap classes to form fields for error display
        for field_name, field in form.fields.items():
            if hasattr(field.widget, 'attrs'):
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs.update({'class': 'form-select'})
                else:
                    field.widget.attrs.update({'class': 'form-control'})

        if not form.is_valid():
            return _validation_errors(
                request, self.template_name, form, change_requests.state(profile))

        cleaned_data = form.cleaned_data

        for field in form.changed_data:
            if field == 'current_password':
                continue
            if hasattr(profile, field):
                setattr(profile, field, cleaned_data[field])
            else:
                # It can only be the email
                assert field == 'email'

                # Does the email already belongs to another user?
                email = cleaned_data['email']
                if accounts.is_taken(email, user):
                    messages.error(
                        request, _('The e-mail address %(email)s already exists.') % {'email': email})
                    return self.get(request)

                user.email = email

            initial_data[field] = cleaned_data[field]

        user.save()
        profile.save()

        messages.success(request, _('Your profile was successfully updated.'))
        return self.get(request)


@method_decorator(login_required, name='dispatch')
class ChangeRequestView(generic.View):
    """Ask the staff to change data of the own, verified profile."""

    template_name = 'registration/change_request.html'

    def dispatch(self, request, *args, **kwargs):
        """Only a verified profile needs a request."""
        if request.user.is_authenticated:
            self.profile = _get_user_and_profile(request)[1]
            if not self.profile:
                return _no_profile_error(request)
            if not self.profile.verified:
                return redirect('registration:user_data')
        return super().dispatch(request, *args, **kwargs)

    def _render(self, request, form, change):
        return render(request, self.template_name, {'form': form, 'change': change})

    def get(self, request):
        """Show the present data, or those of the open request."""
        change = change_requests.open_request(self.profile)
        initial = change_requests.HANDLERS['registration.profile'].current(self.profile)
        if change:
            initial.update(change.new_values, reason=change.reason)
        return self._render(request, ProfileChangeForm(initial=initial), change)

    def post(self, request):
        """Send the request or change the open one."""
        form = ProfileChangeForm(request.POST)
        if form.is_valid():
            values = dict(form.cleaned_data)
            reason = values.pop('reason')
            try:
                change_requests.submit(self.profile, values, reason)
            except change_requests.ChangeRequestError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request, _('Your request was sent. The staff will check it.'))
                return redirect('registration:user_data')
        return self._render(request, form, change_requests.open_request(self.profile))


@method_decorator(login_required, name='dispatch')
class WithdrawChangeRequestView(generic.View):
    """Take the own open request back."""

    http_method_names = ['post']

    def post(self, request):
        """Close the request, unless the staff were faster."""
        profile = _get_user_and_profile(request)[1]
        if not profile:
            return _no_profile_error(request)
        if change_requests.withdraw(profile):
            messages.success(request, _('Your request was withdrawn.'))
        else:
            messages.info(request, _('There is no open request any more.'))
        return redirect('registration:user_data')


class RegisterView(generic.CreateView):
    """A view which shows the form to register a user."""

    model = Profile
    form_class = form = ProfileForm
    template_name = 'registration/register.html'

    def post(self, request):
        """Create a new user, if the email address is not used yet."""
        form = self.form(request.POST)

        if not form.is_valid():
            return _validation_errors(request, self.template_name, form)

        data = form.cleaned_data

        if exceeded('register', client_ip(request), REGISTRATIONS_PER_IP):
            messages.error(request, TOO_MANY)
            return render(request, self.template_name, {"form": form}, status=429)

        email = data['email']
        if accounts.is_taken(email):
            # Same answer as for a new address: nobody learns who is registered.
            self._mail_known_address(request, email)
        else:
            self._create(request, email, data)
        messages.success(request, _('Successfully created user %(email)s') % {'email': email})
        return redirect('registration:user_created')

    def _mail_known_address(self, request, email):
        """The owner gets a link to set the password, once per hour."""
        if exceeded('register-known', email, 1):
            return
        form = PasswordResetForm({'email': email})
        if form.is_valid():
            form.save(
                request=request, use_https=request.is_secure(),
                extra_email_context=PasswordResetView.organization_context())

    def _create(self, request, email, data):
        """Create the account with its profile and mail the link."""
        user = User.objects.create_user(email=email)

        profile = self.model(
            okuser=user,
            first_name=data['first_name'],
            last_name=data['last_name'],
            gender=data['gender'],
            phone_number=data['phone_number'],
            mobile_number=data['mobile_number'],
            birthday=data['birthday'],
            street=data['street'],
            house_number=data['house_number'],
            zipcode=data['zipcode'],
            city=data['city'],
        )
        profile.save()

        send_auth_mail(email, request.get_host(), use_https=request.is_secure())


class PasswordResetView(auth_views.PasswordResetView):
    """
    Overwrite the get_form_class function.

    Because otherwise get_form_class returns None. The reason for that
    behavior is not known.
    """

    form_class = PasswordResetForm

    @staticmethod
    def organization_context():
        """Name of the organization for the mail."""
        from . import organization_config
        return {'ok_name': organization_config.get_organization_name()}

    @property
    def extra_email_context(self):
        """Get extra email context with organization name."""
        return self.organization_context()

    def form_valid(self, form):
        """Send the mail, unless there were too many."""
        # Both are counted, whether the address is known or not.
        if (exceeded('reset', client_ip(self.request), RESETS_PER_IP)
                or exceeded('reset-address', form.cleaned_data['email'].lower(), RESETS_PER_ADDRESS)):
            form.add_error(None, TOO_MANY)
            response = self.form_invalid(form)
            response.status_code = 429
            return response
        return super().form_valid(form)

    def get_form_class(self):
        """Return PasswordResetForm explicitly."""
        return self.form_class


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """
    Overwrite the get_form_class function.

    Because otherwise get_form_class returns None. The reason for that
    behavior is not known.
    """

    def get_form_class(self):
        """Return SetPasswordForm explicitly."""
        return django.contrib.auth.forms.SetPasswordForm
