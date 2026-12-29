from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.http import HttpResponse
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from ok_tools.client_ip import client_ip
from ok_tools.rate_limit import exceeded
from registration.organization_config import get_organization_email
import logging


logger = logging.getLogger('django')

MESSAGES_PER_IP = 20


def _recipient() -> str:
    """Address of the office."""
    return get_organization_email() or settings.OK_EMAIL or settings.EMAIL_HOST_USER


def accessibility_statement(request):
    """Page for the accessibility statement."""
    return render(request, 'accessibility_statement.html')


def accessibility_feedback(request):
    """Page for accessibility feedback."""
    if request.method == 'POST':
        # Processing the feedback form
        name = request.POST.get('name', '')
        email = request.POST.get('email', '')
        url = request.POST.get('url', '')
        barrier_type = request.POST.get('barrier_type', '')
        description = request.POST.get('description', '')
        assistive_tech = request.POST.get('assistive_tech', '')

        # Validation
        if not url or not barrier_type or not description:
            messages.error(request, _('Please fill in all required fields.'))
            return render(request, 'accessibility_feedback.html')

        if exceeded('accessibility', client_ip(request), MESSAGES_PER_IP):
            messages.error(request, _('Too many attempts. Please try again later.'))
            return render(request, 'accessibility_feedback.html', status=429)

        # Send email
        subject = _('Accessibility barrier reported: {barrier_type}').format(barrier_type=barrier_type)
        message = f"""
        Name: {name}
        Email: {email}
        Affected page: {url}
        Type of barrier: {barrier_type}
        Assistive technology: {assistive_tech}

        Description:
        {description}
        """

        try:
            recipient = _recipient()
            if not recipient:
                raise ValueError('No e-mail address of the organization is configured.')
            send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [recipient],
                fail_silently=False,
            )
            messages.success(request, _('Thank you for your message. We will contact you within 2 weeks.'))
            return redirect('accessibility_feedback')
        except Exception:
            logger.exception('Accessibility feedback was not sent.')
            messages.error(request, _('There was an error sending your message. Please try again later.'))

    return render(request, 'accessibility_feedback.html')
