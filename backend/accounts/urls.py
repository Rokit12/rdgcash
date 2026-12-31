from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

T = "accounts/"
urlpatterns = [
    path("signup/", views.signup, name="signup"),
    path("login/", auth_views.LoginView.as_view(template_name=T + "login.html", redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("verify/", views.kyc, name="kyc"),
    path("kyc-file/<int:pk>/<str:field>/", views.kyc_file, name="kyc_file"),
    # Password reset (emails print to the console in development)
    path("password-reset/", auth_views.PasswordResetView.as_view(
        template_name=T + "password_reset.html", email_template_name=T + "password_reset_email.txt",
        subject_template_name=T + "password_reset_subject.txt"), name="password_reset"),
    path("password-reset/sent/", auth_views.PasswordResetDoneView.as_view(template_name=T + "password_reset_done.html"),
         name="password_reset_done"),
    path("reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(template_name=T + "password_reset_confirm.html"),
         name="password_reset_confirm"),
    path("reset/done/", auth_views.PasswordResetCompleteView.as_view(template_name=T + "password_reset_complete.html"),
         name="password_reset_complete"),
]
