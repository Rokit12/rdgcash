from django.urls import include, path
from django.views.generic import TemplateView
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import DefaultRouter

from accounts import api as accounts_api

from . import api, views

router = DefaultRouter()
router.register("currencies", api.CurrencyViewSet)
router.register("countries", api.CountryViewSet)
router.register("billers", api.BillerViewSet, basename="biller")
router.register("wallets", api.WalletViewSet, basename="wallet")
router.register("transactions", api.TransactionViewSet, basename="transaction")
router.register("requests", api.PaymentRequestViewSet, basename="paymentrequest")

api_urls = [
    path("auth/token/", obtain_auth_token, name="api_token"),
    path("auth/register/", accounts_api.register, name="api_register"),
    path("kyc/", accounts_api.kyc, name="api_kyc"),
    path("me/", api.me, name="api_me"),
    path("rates/", api.rates, name="api_rates"),
    path("quote/", api.quote, name="api_quote"),
    path("send/", api.send, name="api_send"),
    path("pay-bill/", api.pay_bill, name="api_pay_bill"),
    path("deposit/", api.deposit, name="api_deposit"),
    path("", include(router.urls)),
]

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", TemplateView.as_view(template_name="pages/about.html"), name="about"),
    path("privacy/", TemplateView.as_view(template_name="pages/privacy.html"), name="privacy"),
    path("terms/", TemplateView.as_view(template_name="pages/terms.html"), name="terms"),
    path("aml-kyc-policy/", TemplateView.as_view(template_name="pages/aml.html"), name="aml_policy"),
    path("cookies/", TemplateView.as_view(template_name="pages/cookies.html"), name="cookies"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("send/", views.send, name="send"),
    path("receive/", views.receive, name="receive"),
    path("pay/", views.pay, name="pay"),
    path("pay/<int:pk>/", views.pay_biller, name="pay_biller"),
    path("requests/", views.requests_view, name="requests"),
    path("requests/<int:pk>/<str:action>/", views.request_action, name="request_action"),
    path("wallets/", views.wallets, name="wallets"),
    path("transactions/", views.transactions, name="transactions"),
    path("transactions/<str:reference>/", views.transaction_detail, name="transaction_detail"),
    path("api/v1/", include(api_urls)),
]
