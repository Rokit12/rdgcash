import mimetypes

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from wallet.services import ensure_wallet

from .forms import KYCForm, SignUpForm
from .models import KYCProfile


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.accepted_terms_at = timezone.now()
        user.save()
        KYCProfile.objects.create(user=user, legal_name=user.get_full_name(), nationality=user.country)
        ensure_wallet(user, user.country.currency)
        login(request, user)
        messages.success(request, f"Welcome to RDGCASH! Your {user.country.currency_id} wallet is ready. "
                                  "Verify your identity to start sending and paying.")
        return redirect("kyc")
    return render(request, "accounts/signup.html", {"form": form})


@login_required
def kyc(request):
    profile, _ = KYCProfile.objects.get_or_create(
        user=request.user, defaults={"legal_name": request.user.get_full_name(), "nationality": request.user.country})
    editable = profile.status in (KYCProfile.Status.UNVERIFIED, KYCProfile.Status.REJECTED)
    form = KYCForm(request.POST or None, request.FILES or None, instance=profile, user=request.user)
    if request.method == "POST":
        if not editable:
            messages.info(request, "Your verification is already submitted.")
            return redirect("kyc")
        if form.is_valid():
            p = form.save(commit=False)
            p.status = KYCProfile.Status.PENDING
            p.submitted_at = timezone.now()
            p.rejection_reason = ""
            p.save()
            messages.success(request, "Thanks! Your documents are under review. This usually takes less than a day.")
            return redirect("kyc")
    from wallet.models import Transaction
    demo_credit = Transaction.objects.filter(receiver_wallet__user=request.user, channel="DEMO CREDIT").first()
    return render(request, "accounts/kyc.html", {"form": form, "profile": profile, "editable": editable,
                                                 "demo_credit": demo_credit})


@staff_member_required
def kyc_file(request, pk, field):
    """Serve a KYC document to staff only."""
    if field not in ("id_front", "id_back", "selfie", "business_document"):
        raise Http404
    f = getattr(get_object_or_404(KYCProfile, pk=pk), field)
    if not f:
        raise Http404
    ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    resp = FileResponse(f.open("rb"), content_type=ctype)
    resp["Cache-Control"] = "no-store"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp
