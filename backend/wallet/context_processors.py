def pending_requests(request):
    if request.user.is_authenticated:
        ctx = {"pending_request_count": request.user.requests_received.filter(status="PENDING").count()}
        if request.user.is_staff:
            from accounts.models import KYCProfile
            ctx["bo_pending_kyc"] = KYCProfile.objects.filter(status="PENDING").count()
        return ctx
    return {}


def company(request):
    from django.conf import settings
    return {"COMPANY": settings.COMPANY}
