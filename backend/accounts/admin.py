from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import KYCProfile, User


class KYCInline(admin.StackedInline):
    model = KYCProfile
    fk_name = "user"
    extra = 0
    fields = ("status", "legal_name", "id_type", "id_number", "submitted_at", "reviewed_at", "rejection_reason")
    readonly_fields = ("submitted_at", "reviewed_at")


@admin.register(User)
class RDGUserAdmin(UserAdmin):
    list_display = ("username", "display_name", "email", "phone", "country", "kyc_status", "is_merchant", "is_active")
    list_filter = ("is_merchant", "kyc__status", "country__region", "country", "is_active")
    search_fields = ("username", "email", "phone", "business_name")
    inlines = [KYCInline]
    fieldsets = UserAdmin.fieldsets + (("RDGCASH", {"fields": ("phone", "country", "is_merchant", "business_name", "accepted_terms_at")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("RDGCASH", {"fields": ("email", "phone", "country", "is_merchant", "business_name")}),)


@admin.register(KYCProfile)
class KYCAdmin(admin.ModelAdmin):
    list_display = ("user", "legal_name", "nationality", "id_type", "status", "submitted_at", "reviewed_by")
    list_filter = ("status", "id_type", "nationality")
    search_fields = ("user__username", "user__email", "legal_name", "id_number")
    readonly_fields = ("documents", "submitted_at", "reviewed_at", "reviewed_by")
    exclude = ("id_front", "id_back", "selfie", "business_document")
    actions = ["approve", "reject"]

    @admin.display(description="Documents (staff only)")
    def documents(self, obj):
        links = [format_html('<a href="{}" target="_blank">{}</a>', reverse("kyc_file", args=[obj.pk, f]), label)
                 for f, label in (("id_front", "ID front"), ("id_back", "ID back"), ("selfie", "Selfie"),
                                  ("business_document", "Business document")) if getattr(obj, f)]
        return format_html(" · ".join(["{}"] * len(links)), *links) if links else "No files uploaded"

    @admin.action(description="Approve selected (mark verified)")
    def approve(self, request, qs):
        n = qs.update(status=KYCProfile.Status.VERIFIED, reviewed_at=timezone.now(), reviewed_by=request.user, rejection_reason="")
        from wallet.services import grant_demo_credit
        for p in qs.select_related("user"):
            grant_demo_credit(p.user)
        self.message_user(request, f"{n} profile(s) verified.", messages.SUCCESS)

    @admin.action(description="Reject selected (ask customer to resubmit)")
    def reject(self, request, qs):
        n = qs.update(status=KYCProfile.Status.REJECTED, reviewed_at=timezone.now(), reviewed_by=request.user,
                      rejection_reason="Documents were unclear or did not match. Please upload them again.")
        self.message_user(request, f"{n} profile(s) sent back for resubmission.", messages.WARNING)
