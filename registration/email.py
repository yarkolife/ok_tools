from . import accounts
from .models import Profile
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMultiAlternatives
from django.template import loader
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from typing import Any
import logging


logger = logging.getLogger('django')
UserModel = get_user_model()


def send_mail(
    subject_template_name: str,
    email_template_name: str,
    context: dict[str, Any],
    from_email: str,
    to_email: str,
    html_email_template_name: str | None = None,
    attachments: list | None = None,
) -> None:
    """
    Send a django.core.mail.EmailMultiAlternatives to `to_email`.

    Copied from https://github.com/django/django/blob/48501c84ad54971af25c10b3544aee91b6275c86/django/contrib/auth/forms.py#L262 # noqa
    """
    subject = loader.render_to_string(subject_template_name, context)
    # Email subject *must not* contain newlines
    subject = "".join(subject.splitlines())
    body = loader.render_to_string(email_template_name, context)

    email_message = EmailMultiAlternatives(
        subject, body, from_email, [to_email])
    if html_email_template_name:
        html_email = loader.render_to_string(html_email_template_name, context)
        email_message.attach_alternative(html_email, "text/html")

    if attachments:
        for filename, content, mime_type in attachments:
            email_message.attach(filename, content, mime_type)

    email_message.send()


def send_auth_mail(
    email: str,
    domain: str,
    subject_template_name="registration/password_set_subject_customized.txt",
    email_template_name="registration/password_set_email_customized.html",
    use_https=False,
    token_generator=default_token_generator,
    from_email=settings.EMAIL_HOST_USER,
    extra_email_context=None,
):
    """Generate link for setting password and send it to the user."""
    user = accounts.find(email)
    if user is None:
        logger.error('User with E-Mail %s does not exist.', accounts.masked(email))
        raise UserModel.DoesNotExist
    # The mail goes to the address of the account, not to what was typed.
    email = user.email
    try:
        profile = Profile.objects.get(okuser=user)
    except Profile.DoesNotExist:
        logger.error('Profile for user %s does not exist.', user.pk)
        raise

    # explicit if/else for branch coverage
    if use_https:
        protocol = "https"
    else:
        protocol = "http"

    from . import organization_config
    
    context = {
        "first_name": profile.first_name,
        "email": email,
        "domain": domain,
        "ok_name": organization_config.get_organization_name(),
        "uid": urlsafe_base64_encode(force_bytes(user.pk)),
        "user": user,
        "token": token_generator.make_token(user),
        "protocol": protocol,
        **(extra_email_context or {}),
    }
    send_mail(
        subject_template_name,
        email_template_name,
        context,
        from_email,
        email,
    )
