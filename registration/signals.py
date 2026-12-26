from .email import send_mail
from . import organization_config
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import Signal
from django.dispatch import receiver
import logging


logger = logging.getLogger('django')


signal = Signal()


@receiver(post_save, sender='registration.Profile')
def close_change_request(sender, instance, **kwargs):
    """A profile that is not verified is edited directly again."""
    if not instance.verified and not kwargs.get('created') and not kwargs.get('raw'):
        from .change_requests import close_unneeded
        close_unneeded(instance)


@receiver(signal)
def send_verification_mail(sender, obj=None, request=None, **kwargs):
    """Send the mail, if the profile was verified."""
    assert obj.verified
    if obj.okuser is None:
        # no email when the profile has no user
        return

    send_mail(
        email_template_name='email/confirm_verification_body.html',
        subject_template_name='email/confirm_verification_subject.txt',
        context={
            "first_name": obj.first_name,
            "ok_name": organization_config.get_organization_name(),
            "domain": request.get_host(),
        },
        from_email=settings.EMAIL_HOST_USER,
        to_email=obj.okuser.email,
    )
