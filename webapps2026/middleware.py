from django.urls import reverse


def sliding_session(get_response):
    """Restart the idle timeout on every request except the badge poll.

    base.html polls every thirty seconds, so SESSION_SAVE_EVERY_REQUEST would
    keep an unattended tab signed in forever.
    """
    def middleware(request):
        response = get_response(request)
        if request.path != reverse('notification_count'):
            request.session.modified = True
        return response

    return middleware
