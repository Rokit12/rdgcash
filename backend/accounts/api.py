"""Registration and KYC endpoints for mobile apps."""
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, parser_classes, permission_classes, throttle_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from wallet.services import ensure_wallet

from .forms import KYCForm, SignUpForm
from .models import KYCProfile


class RegisterThrottle(AnonRateThrottle):
    rate = "10/hour"


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RegisterThrottle])
def register(request):
    """Fields: first_name, last_name, username, email, phone, country, password1, password2,
    accept_terms=true, optional is_merchant + business_name. Returns an auth token."""
    form = SignUpForm(request.data)
    if not form.is_valid():
        return Response(form.errors, status=status.HTTP_400_BAD_REQUEST)
    user = form.save(commit=False)
    user.accepted_terms_at = timezone.now()
    user.save()
    KYCProfile.objects.create(user=user, legal_name=user.get_full_name(), nationality=user.country)
    ensure_wallet(user, user.country.currency)
    token, _ = Token.objects.get_or_create(user=user)
    return Response({"token": token.key, "username": user.username, "kyc_status": "UNVERIFIED"},
                    status=status.HTTP_201_CREATED)


class KYCStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = KYCProfile
        fields = ["status", "legal_name", "id_type", "submitted_at", "reviewed_at", "rejection_reason"]


@api_view(["GET", "POST"])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def kyc(request):
    """GET: verification status. POST (multipart): submit details and documents."""
    profile, _ = KYCProfile.objects.get_or_create(user=request.user)
    if request.method == "GET":
        return Response(KYCStatusSerializer(profile).data)
    if profile.status not in (KYCProfile.Status.UNVERIFIED, KYCProfile.Status.REJECTED):
        return Response({"detail": "Verification already submitted."}, status=status.HTTP_409_CONFLICT)
    form = KYCForm(request.data, request.FILES, instance=profile, user=request.user)
    if not form.is_valid():
        return Response(form.errors, status=status.HTTP_400_BAD_REQUEST)
    p = form.save(commit=False)
    p.status, p.submitted_at, p.rejection_reason = KYCProfile.Status.PENDING, timezone.now(), ""
    p.save()
    return Response(KYCStatusSerializer(p).data, status=status.HTTP_201_CREATED)
