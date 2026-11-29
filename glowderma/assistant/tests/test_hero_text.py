"""AI texts for a hero slide (``assistant.hero_text``, admin contract §2.22) with the fake content model: the
keys of a request, the product assistant's own checks on every answer, the limits it shares, and that nothing
is written to the slide or the product."""

from __future__ import annotations

from typing import Any

import pytest
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from glowderma.accounts.models import StaffUser
from glowderma.accounts.tests.factories import StaffUserFactory
from glowderma.assistant import hero_text, services
from glowderma.assistant.models import AssistantSettings, GenerationJob
from glowderma.catalog import hero
from glowderma.catalog.models import HeroSlide, HeroSlideContent, Product
from glowderma.catalog.tests.factories import ProductFactory
from glowderma.core import enums
from glowderma.core.models import AuditEntry
from glowderma.integrations.llm.fake import FakeContentModel
from glowderma.integrations.llm.ports import GenerationResult

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clean_fakes", "assistant_on")]
URL = "/api/v1/admin/assistant/hero-text/"


def make_product(**fields: Any) -> Product:
    defaults: dict[str, Any] = {
        "name_uz": "Keracnyl serum",
        "description_uz": "Muammoli teri uchun yengil serum, 30 ml. Tarkibida glikol kislotasi bor.",
        "ingredients_uz": "Aqua, Glycolic Acid, Niacinamide",
        "status": enums.ProductStatus.HIDDEN,
    }
    return ProductFactory.create(**{**defaults, **fields})


def make_slide(product: Product | None = None, actor: StaffUser | None = None) -> HeroSlide:
    return hero.create_slide(product or make_product(), actor=actor or StaffUserFactory.create())


def start(slide: HeroSlide, **kwargs: Any) -> GenerationJob:
    actor = kwargs.pop("actor", None) or StaffUserFactory.create()
    result = hero_text.start(slide.pk, actor=actor, **kwargs)
    assert result.job is not None
    return result.job


def run(job: GenerationJob) -> GenerationJob:
    services.run_job(job.pk)
    return GenerationJob.objects.get(pk=job.pk)


def answer(*items: tuple[str, str], **extra: Any) -> GenerationResult:
    data = {"suggestions": [{"key": key, "value": value} for key, value in items], **extra}
    return GenerationResult(data=data, input_tokens=900, output_tokens=300, model="gemini-test")


def test_a_request_asks_every_text_in_every_language_and_an_icon_per_benefit(
    fake_llm: FakeContentModel,
) -> None:
    slide = make_slide()
    job = start(slide, current={"hero.uz.headline": "  Keracnyl   Serum "})
    texts = [f"hero.{lang}.{field}" for lang in ("uz", "ru", "en") for field in hero_text.FIELDS]
    assert job.fields == [*texts, "hero.icon.1", "hero.icon.2", "hero.icon.3"]
    assert (job.mode, job.product_id, job.languages) == ("hero", slide.product_id, ["uz", "ru", "en"])
    assert job.input_snapshot["hero.uz.headline"] == "Keracnyl Serum"

    done = run(job)
    assert done.state == enums.JobState.SUCCEEDED, done.error_code
    request = fake_llm.calls[-1]
    assert "one promotional slide" in request.prompt and "droplet, leaf, shield" in request.prompt
    assert (
        "Never mention prices" in request.prompt and "price" not in request.prompt.split("<product_data>")[1]
    )
    suggested = {item["key"]: item for item in done.suggestions}
    assert set(suggested) == set(job.fields)
    assert suggested["hero.icon.2"]["suggested"] == "sparkles"
    assert suggested["hero.uz.headline"]["current"] == "Keracnyl Serum"
    assert done.cost_usd > 0
    # Nothing is written: the slide's draft and the product are as they were.
    assert HeroSlideContent.objects.get(slide=slide).headline_uz == ""
    assert Product.objects.get(pk=slide.product_id).name_uz == "Keracnyl serum"


def test_writing_one_part_again_asks_only_for_it(fake_llm: FakeContentModel) -> None:
    job = start(make_slide(), languages=["ru", "en"], fields=["headline", "benefit2"])
    assert job.fields == [
        "hero.ru.headline",
        "hero.ru.benefit2",
        "hero.en.headline",
        "hero.en.benefit2",
        "hero.icon.2",
    ]
    refused: list[dict[str, Any]] = [
        {"languages": []},
        {"fields": []},
        {"languages": ["de"]},
        {"fields": ["price"]},
    ]
    for wrong in refused:
        with pytest.raises(ValidationError):
            hero_text.start(make_slide().pk, actor=StaffUserFactory.create(), **wrong)


def test_an_answer_is_checked_like_every_assistant_text(fake_llm: FakeContentModel) -> None:
    slide = make_slide()
    job = start(slide, languages=["uz", "ru"], current={"hero.uz.subtitle": "Kundalik parvarish"})
    fake_llm.push(
        answer(
            ("hero.uz.headline", "Keracnyl Serum"),
            ("hero.uz.subtitle", "Kundalik parvarish"),  # what the form already says
            ("hero.uz.badge", "SPF 50 himoya"),  # an SPF the product data does not have
            ("hero.uz.benefit1", "Tarkibida 12% kislota"),  # a percentage that is not in the data
            ("hero.uz.benefit2", "Klinik isbotlangan natija"),  # a claim the data does not make
            ("hero.uz.benefit3", "x" * 49),  # one character too long
            ("hero.ru.headline", "Керакнил Сыворотка"),
            ("hero.ru.price", "265 000 сум"),  # not a key of the request
            ("hero.icon.1", "rocket"),  # not an icon the website draws
            ("hero.icon.2", " Flask. "),  # a name is read whatever its case and punctuation
            skipped=[{"key": "hero.ru.badge", "reason": "the data names no product line"}],
        )
    )
    done = run(job)
    suggested = {item["key"]: item for item in done.suggestions}
    assert set(suggested) == {"hero.uz.headline", "hero.uz.benefit2", "hero.ru.headline", "hero.icon.2"}
    assert suggested["hero.uz.benefit2"]["warnings"] == ["unsupported_claim"]
    assert suggested["hero.uz.benefit2"]["checked"] is False
    notes = {(note["code"], note.get("key"), note.get("reason")) for note in done.warnings}
    assert ("unchanged", "hero.uz.subtitle", None) in notes
    assert ("rejected", "hero.uz.badge", "unsupported_spf") in notes
    assert ("rejected", "hero.uz.benefit1", "unsupported_number") in notes
    assert ("rejected", "hero.uz.benefit3", "too_long") in notes
    assert ("rejected", "hero.icon.1", "unknown_icon") in notes
    assert ("skipped", "hero.ru.badge", "the data names no product line") in notes
    assert {"code": "dropped", "count": 1} in done.warnings


def test_a_product_with_only_a_name_has_nothing_to_write_from() -> None:
    bare = make_product(description_uz="", ingredients_uz="", short_description_uz="Test")
    with pytest.raises(hero_text.NoProductFacts) as refused:
        hero_text.start(make_slide(bare).pk, actor=StaffUserFactory.create())
    assert refused.value.default_code == "hero_text_no_facts"
    assert not GenerationJob.objects.exists()


def test_one_job_at_a_time_per_product_and_the_assistants_switch(assistant_on: AssistantSettings) -> None:
    actor = StaffUserFactory.create()
    slide = make_slide()
    first = hero_text.start(slide.pk, actor=actor)
    again = hero_text.start(make_slide(slide.product).pk, actor=actor)  # another slide of the same product
    assert first.created is True and again.created is False and again.job == first.job

    other = make_slide()
    services.start_job(other.product_id, mode=enums.AssistantMode.FILL_MISSING, languages=["ru"], actor=actor)
    with pytest.raises(hero_text.AssistantBusy):
        hero_text.start(other.pk, actor=actor)

    # and the other way round: the product editor is not handed a slide's text job
    with pytest.raises(services.AssistantBusy):
        services.start_job(
            slide.product_id, mode=enums.AssistantMode.FILL_MISSING, languages=["ru"], actor=actor
        )

    with pytest.raises(ValidationError):  # the product's own endpoint does not start a slide's texts
        services.start_job(make_product().pk, mode=enums.AssistantMode.HERO, languages=["uz"], actor=actor)
    with pytest.raises(ValidationError):
        hero_text.start(999_999, actor=actor)
    assistant_on.enabled = False
    assistant_on.save()
    with pytest.raises(services.AssistantDisabled):
        hero_text.start(make_slide().pk, actor=actor)


def test_suggestions_are_taken_into_the_form_never_applied(fake_llm: FakeContentModel) -> None:
    actor = StaffUserFactory.create()
    slide = make_slide()
    done = run(start(slide, languages=["uz"], fields=["headline", "subtitle"], actor=actor))
    with pytest.raises(services.JobNotReviewable):
        services.apply_job(done.pk, [services.ApplyItem(key="hero.uz.headline", value="x")], actor=actor)
    accepted = services.accept_job(done.pk, ["hero.uz.headline"], actor=actor)
    assert accepted.outcome == enums.AssistantJobOutcome.PARTIAL
    assert AuditEntry.objects.filter(action="assistant.suggestions_accepted").count() == 1
    assert HeroSlideContent.objects.get(slide=slide).headline_uz == ""


def test_the_endpoint(staff_client: APIClient, anon_client: APIClient, fake_llm: FakeContentModel) -> None:
    slide = make_slide()
    body = {"slide_id": slide.pk, "languages": ["uz"], "parts": ["headline"], "current": {}}
    created = staff_client.post(URL, body, format="json")
    assert created.status_code == 202, created.content
    job = created.json()["job"]
    assert (job["mode"], job["state"]) == ("hero", "queued")
    assert staff_client.post(URL, body, format="json").status_code == 200
    services.run_job(job["id"])
    polled = staff_client.get(f"/api/v1/admin/assistant/jobs/{job['id']}/").json()
    suggestions = polled["result"]["suggestions"]
    assert [item["key"] for item in suggestions] == ["hero.uz.headline"]
    assert suggestions[0]["max_length"] == 60

    missing = staff_client.post(URL, {"slide_id": 999_999}, format="json")
    assert [(e["field"], e["code"]) for e in missing.json()["errors"]] == [("slide_id", "does_not_exist")]
    wrong = staff_client.post(URL, {"slide_id": slide.pk, "parts": ["price"]}, format="json")
    assert wrong.json()["errors"][0]["field"] == "parts.0"
    bare = make_slide(make_product(description_uz="", ingredients_uz=""))
    assert staff_client.post(URL, {"slide_id": bare.pk}, format="json").json()["code"] == "hero_text_no_facts"
    assert anon_client.post(URL, body, format="json").status_code == 401


def test_a_key_answered_in_another_language_is_asked_once_more(fake_llm: FakeContentModel) -> None:
    job = start(make_slide(), languages=["ru"], fields=["headline", "subtitle", "benefit1"])
    fake_llm.push(
        answer(
            ("hero.ru.headline", "Keracnyl Serum"),  # a name: fine in Latin
            ("hero.ru.subtitle", "Muammoli teri uchun yengil serum"),  # Uzbek under a Russian key
            ("hero.ru.benefit1", "Glikol kislotasi o‘z ichiga oladi"),
            ("hero.icon.1", "flask"),
        )
    )
    fake_llm.push(
        answer(
            ("hero.ru.subtitle", "Лёгкая сыворотка для проблемной кожи"),
            ("hero.ru.benefit1", "Tarkibida glikol kislotasi bor"),  # still Uzbek: refused, not shown
        )
    )
    done = run(job)
    suggested = {item["key"]: item["suggested"] for item in done.suggestions}
    assert suggested == {
        "hero.ru.headline": "Keracnyl Serum",
        "hero.ru.subtitle": "Лёгкая сыворотка для проблемной кожи",
        "hero.icon.1": "flask",
    }
    assert {"code": "rejected", "key": "hero.ru.benefit1", "reason": "wrong_language"} in done.warnings
    first, second = fake_llm.calls[-2:]
    assert "wrong language" not in first.prompt and "wrong language" in second.prompt
    assert "hero.ru.subtitle" in second.prompt and "hero.ru.headline —" not in second.prompt
    assert done.input_tokens == 1800 and done.output_tokens == 600  # both calls are counted
