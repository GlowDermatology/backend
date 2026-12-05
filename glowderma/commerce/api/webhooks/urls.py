"""Provider callbacks (customer contract §2.13), mounted at ``api/v1/webhooks/``."""

from django.urls import URLPattern, URLResolver, path, re_path

from glowderma.commerce.api.webhooks import alifpay, bts, click, payme, uzum, yandex

urlpatterns: list[URLPattern | URLResolver] = [
    path("click/prepare/", click.ClickPrepareView.as_view()),
    path("click/complete/", click.ClickCompleteView.as_view()),
    path("payme/", payme.PaymeView.as_view()),
    path("bts/", bts.BtsWebhookView.as_view()),
    path("yandex-delivery/", yandex.YandexDeliveryWebhookView.as_view()),
    # with or without the trailing slash: Uzum's terminal is configured by hand, and APPEND_SLASH cannot
    # redirect a POST
    re_path(r"^uzum/?$", uzum.UzumWebhookView.as_view()),
    # the per-invoice URL is built by us with the slash, but a refused webhook is a payment Alifpay reverses:
    # tolerate its absence all the same
    re_path(r"^alifpay/?$", alifpay.AlifpayWebhookView.as_view()),
]
