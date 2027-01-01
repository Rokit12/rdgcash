from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "RDGCASH Admin"
admin.site.site_title = "RDGCASH"
admin.site.index_title = "System administration"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("staff/", include("backoffice.urls")),
    path("", include("wallet.urls")),
]
