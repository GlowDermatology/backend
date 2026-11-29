"""AI texts for a hero slide (admin contract §2.22): the headline, the subtitle, the badge and up to three
benefits with their icons, in Uzbek, Russian and English, written from the product's own data.

It is the product assistant's own job (:class:`GenerationJob`, mode ``hero``), so it shares everything that
already guards a generation: the switch and the provider of the ops console, the administrators' style
guidance, the person's daily limit, the day and month budgets, the worker, the retry on a malformed answer,
the usage and cost on the job, and the checks of every answer (length, numbers and SPF values the product
data does not have, unsupported claims flagged, placeholders never facts). The keys are
``hero.<lang>.<field>`` and ``hero.icon.<n>`` (``assistant.validation``); an icon outside the website's
allowlist is rejected.

Nothing is written to the slide: the suggestions wait on the job, the editor shows them, and the person takes
the ones they want into the (unsaved) form (``assistant/jobs/{id}/accept/``). ``current`` carries the form's
values, so a suggestion equal to what is there is reported as unchanged and an approved text is never
overwritten without the person choosing it.

A product with nothing but a name has no facts to write benefits from: the start is refused and says so.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from glowderma.assistant import prompts, validation
from glowderma.assistant import services as assistant
from glowderma.assistant.models import GenerationJob
from glowderma.catalog.models import HeroSlide
from glowderma.core import enums
from glowderma.core.api.exceptions import Conflict, field_error
from glowderma.core.uzsource import N_

logger = logging.getLogger(__name__)

LANGUAGES = ("uz", "ru", "en")
FIELDS = ("headline", "subtitle", "badge", "benefit1", "benefit2", "benefit3")
FACT_FIELDS = ("short_description", "description", "ingredients", "usage")


class AssistantBusy(Conflict):
    default_code = "assistant_busy"
    default_detail = N_("AI hozir shu mahsulot ustida ishlayapti: tugashini kutib, qayta urinib ko‘ring.")


class NoProductFacts(Conflict):
    default_code = "hero_text_no_facts"
    default_detail = N_(
        "Mahsulotning tavsifi, tarkibi yoki qo‘llash usuli yozilmagan: AI yozadigan ma’lumot yo‘q. Avval "
        "mahsulot kartasini to‘ldiring."
    )


def targets_of(languages: Sequence[str], fields: Sequence[str]) -> list[str]:
    """The keys of a request: each field in each language, then one icon per benefit asked for."""
    keys = [f"hero.{language}.{field}" for language in LANGUAGES if language in languages for field in fields]
    keys += [f"hero.icon.{field[-1]}" for field in fields if field.startswith("benefit")]
    return keys


def _has_facts(product: Any) -> bool:
    return any(
        not validation.is_placeholder(getattr(product, f"{field}_{language}", ""))
        for field in FACT_FIELDS
        for language in LANGUAGES
    )


def start(
    slide_id: int,
    *,
    languages: Sequence[str] = LANGUAGES,
    fields: Sequence[str] = FIELDS,
    current: Mapping[str, str] | None = None,
    actor: Any,
) -> assistant.StartResult:
    """Queue the slide's texts (``created``) or return the hero job still running for its product. ``fields``
    and ``languages`` narrow it to what the person asked to write again."""
    settings = assistant.get_settings()
    if not settings.enabled:
        raise assistant.AssistantDisabled()
    config = assistant.get_provider(settings)
    if config is None or not assistant.provider_ready(config):
        raise assistant.AssistantNotConfigured()
    slide = HeroSlide.objects.select_related("product").filter(pk=slide_id).first()
    if slide is None:
        raise ValidationError({"slide_id": [field_error("does_not_exist")]})
    chosen_languages = [language for language in LANGUAGES if language in languages]
    chosen_fields = [field for field in FIELDS if field in fields]
    if not chosen_languages:
        raise ValidationError({"languages": [field_error("required")]})
    if not chosen_fields:
        raise ValidationError({"fields": [field_error("required")]})
    product = slide.product
    if not _has_facts(product):
        raise NoProductFacts()
    targets = targets_of(chosen_languages, chosen_fields)
    snapshot = {key: " ".join(str((current or {}).get(key) or "").split()) for key in targets}
    active = assistant._active_job(product.pk)
    if active is not None:
        if active.mode != enums.AssistantMode.HERO:
            raise AssistantBusy()
        return assistant.StartResult(job=active, created=False)
    if assistant.jobs_today(actor) >= settings.per_user_daily_jobs:
        raise assistant.DailyLimitReached()
    assistant._check_budgets(settings)
    try:
        with transaction.atomic():
            job = GenerationJob.objects.create(
                product=product,
                created_by=actor,
                mode=enums.AssistantMode.HERO,
                languages=chosen_languages,
                fields=targets,
                input_snapshot=snapshot,
                provider=config.provider,
                model_id=config.model_id,
                rules_version=prompts.RULES_VERSION,
            )
            assistant._announce(job)
    except IntegrityError:  # a concurrent start for the same product won the one-active-job slot
        active = assistant._active_job(product.pk)
        if active is None or active.mode != enums.AssistantMode.HERO:
            raise AssistantBusy() from None
        return assistant.StartResult(job=active, created=False)
    logger.info("hero text job %s queued (slide %s, %s keys)", job.pk, slide.pk, len(targets))
    return assistant.StartResult(job=job, created=True)


__all__ = [
    "FIELDS",
    "LANGUAGES",
    "AssistantBusy",
    "NoProductFacts",
    "start",
    "targets_of",
]
