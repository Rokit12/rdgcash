from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="backoffice/login.html", redirect_authenticated_user=False,
                                                next_page="bo_overview"), name="bo_login"),
    path("", views.overview, name="bo_overview"),
    path("kyc/", views.kyc_queue, name="bo_kyc"),
    path("kyc/<int:pk>/", views.kyc_detail, name="bo_kyc_detail"),
    path("users/", views.users, name="bo_users"),
    path("users/<int:pk>/", views.user_detail, name="bo_user"),
    path("transactions/", views.transactions, name="bo_transactions"),
    path("fx/", views.fx_view, name="bo_fx"),
    path("billers/", views.billers, name="bo_billers"),
    path("audit/", views.audit, name="bo_audit"),
    path("staff/", views.staff_logins, name="bo_staff"),
]
