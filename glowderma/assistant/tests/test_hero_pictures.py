"""Hero slide pictures (admin contract §2.22): where the product stands for each layout, the pipeline with
fakes (the product's own pixels, the shapes the models make, the calm side), the job and using its picture
for a slide."""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from django.core.files.storage import default_storage
from django.test import override_settings
from PIL import Image
from rest_framework.test import APIClient

from glowderma.accounts.models import StaffUser
from glowderma.assistant.models import SceneJob, SceneSettings
from glowderma.assistant.scenes import banner, hero, pipeline, prompts
from glowderma.assistant.scenes import services as scene_services
from glowderma.assistant.scenes.templates import Template
from glowderma.assistant.tests.test_scene_jobs import ADMIN, photo_bytes, saved_image, template
from glowderma.catalog import hero as catalog_hero
from glowderma.catalog import services as catalog_services
from glowderma.catalog.models import HeroSlide, HeroSlideContent
from glowderma.core import compose, enums
from glowderma.core.media_storage import missing_names
from glowderma.core.models import AuditEntry
from glowderma.integrations.llm.ports import GenerationResult
from glowderma.integrations.llm.registry import fake_content_model, fake_image_model
from glowderma.integrations.secret import Secret
from glowderma.integrations.segmentation.registry import fake_segmenter

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clean_fakes")]
SAMPLE = Path(scene_services.__file__).with_name("assets") / "sample-product.webp"
MARBLE = Template(
    key="marble", kind="ai_scene", name={}, params={}, prompt="White marble, a sprig at the left."
)
LAYOUTS = list(enums.HeroLayout.values)


@pytest.fixture(autouse=True)
def media_root(tmp_path: Path) -> Iterator[None]:
    with override_settings(MEDIA_ROOT=tmp_path / "media"):
        for fake in (fake_segmenter(), fake_image_model(), fake_content_model()):
            fake.reset()
        yield
        for fake in (fake_segmenter(), fake_image_model(), fake_content_model()):
            fake.reset()


@pytest.fixture
def ai_on() -> SceneSettings:
    row = SceneSettings.objects.get()
    row.enabled = row.ai_enabled = True
    row.save()
    return row


def sample_cutout() -> banner.Cutout:
    with Image.open(SAMPLE) as source:
        analysis = pipeline.analysis_of_cutout(source.convert("RGBA"))
    return banner.Cutout(product_id=1, photo=analysis.photo, mask=analysis.mask, box=analysis.box)


def fake_providers() -> pipeline.Providers:
    return pipeline.Providers(
        segmenter=fake_segmenter(),
        image_model=fake_image_model(),
        content_model=fake_content_model(),
        api_key=Secret("k"),
    )


# --- where the product stands -------------------------------------------------------------------------------


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("box", [(0, 0, 200, 600), (0, 0, 700, 500), (0, 0, 90, 120)])
def test_the_product_stands_in_its_area_and_the_text_side_is_free(
    layout: str, box: tuple[int, int, int, int]
) -> None:
    frame = hero.frame_of("desktop", layout)
    width, height = frame.size
    assert width / height == 5 / 4 and frame.ratio == "5:4"
    x0, y0, x1, y1 = hero.plan(box, frame)
    assert frame.left * width - 1 <= x0 and x1 <= frame.right * width + 1
    assert frame.top * height - 1 <= y0 and y1 == round(frame.baseline * height)
    # the shape is kept, and a small photo is never enlarged past the limit
    assert abs((x1 - x0) / (y1 - y0) - box[2] / box[3]) < 0.02
    assert (y1 - y0) / box[3] <= banner.MAX_UPSCALE + 0.01
    # tablets show the 5:4 picture at 3:2: the product is inside the band that crop keeps
    assert y0 >= height / 12 and y1 <= height * 11 / 12
    if frame.calm == "left":
        assert x0 >= 0.55 * width
    elif frame.calm == "right":
        assert x1 <= 0.45 * width
    else:
        assert y1 <= 0.71 * height and abs((x0 + x1) / 2 - width / 2) <= 1


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_phone_picture_keeps_the_product_high_whatever_the_layout(layout: str) -> None:
    frame = hero.frame_of("mobile", layout)
    assert frame is hero.PHONE and frame.ratio == "4:5" and frame.size[0] / frame.size[1] == 4 / 5
    _x0, y0, _x1, y1 = hero.plan((0, 0, 200, 600), frame)
    assert y0 >= 0.07 * frame.size[1] - 1 and y1 <= 0.61 * frame.size[1]


# --- the pipeline -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("shape", "layout"),
    [("desktop", "editorial_left"), ("desktop", "editorial_right"), ("mobile", "clinical")],
)
def test_the_picture_is_the_models_own_shape_with_the_products_pixels(shape: str, layout: str) -> None:
    usage = pipeline.Usage()
    cutout = sample_cutout()
    frame = hero.frame_of(shape, layout)
    result = hero.with_product(cutout, frame, MARBLE, fake_providers(), pipeline.Config(), usage)
    assert result.final.size == frame.size  # nothing is cropped after the scene is built
    request = fake_image_model().calls[0]
    assert request.aspect_ratio == frame.ratio and "THE PRODUCT IS LOCKED" in request.prompt
    assert prompts.HERO_CALM[frame.calm] in request.prompt
    for word in ("banner", "headline", "advert"):
        assert word not in request.prompt.lower()  # words that invite a model to letter the picture
    with Image.open(BytesIO(request.images[0].data)) as sent:
        assert sent.size == frame.size
    # the product's own pixels, untouched (the pipeline raises otherwise; checked again here)
    target = hero.plan(cutout.box, frame)
    scale = (target[3] - target[1]) / (cutout.box[3] - cutout.box[1])
    placed = compose.place(
        cutout.photo,
        cutout.mask,
        cutout.box,
        compose.Layout(width=frame.size[0], height=frame.size[1], scale=scale, box=target),
    )
    assert compose.interior_difference(result.final, placed) == 0
    assert result.product_boxes == [target]
    assert usage.image_calls == 1 and usage.text_calls == 1  # the scene and the quality check


def test_props_named_on_the_text_side_go_to_the_other_side() -> None:
    scene = "A sprig at the far left edge, a stone on the right."
    assert prompts.hero_scene(scene, "left") == "A sprig at the far right edge, a stone on the right."
    assert prompts.hero_scene(scene, "right") == "A sprig at the far left edge, a stone on the left."
    assert prompts.hero_scene(scene, "bottom") == scene
    left = prompts.bria_hero(scene, "Warm light.", calm="left")
    assert left.startswith("The left half is empty") and "far right edge" in left
    assert len(left.split()) <= prompts.BRIA_MAX_WORDS


def test_a_model_that_moves_the_product_is_retried_then_refused() -> None:
    drifting = Template(key="x", kind="ai_scene", name={}, params={}, prompt="Marble [fake-drift]")
    frame = hero.frame_of("desktop", "spotlight")
    with pytest.raises(pipeline.SceneError) as caught:
        hero.with_product(
            sample_cutout(),
            frame,
            drifting,
            fake_providers(),
            pipeline.Config(max_attempts=2),
            pipeline.Usage(),
        )
    assert caught.value.code == pipeline.PRODUCT_DRIFT and len(fake_image_model().calls) == 2
    assert "previous attempt moved" in fake_image_model().calls[1].prompt


def test_the_quality_check_rejects_text_in_the_picture() -> None:
    lettered = GenerationResult(
        data={name: name == "text_or_letters" for name in prompts.HERO_QA_FIELDS},
        input_tokens=300,
        output_tokens=20,
        model="fake",
    )
    fake_content_model().push(lettered)
    fake_content_model().push(lettered)
    frame = hero.frame_of("desktop", "editorial_left")
    with pytest.raises(pipeline.SceneError) as caught:
        hero.with_product(
            sample_cutout(),
            frame,
            MARBLE,
            fake_providers(),
            pipeline.Config(max_attempts=2),
            pipeline.Usage(),
        )
    assert caught.value.code == pipeline.RESULT_REJECTED


# --- the job ------------------------------------------------------------------------------------------------


def slide_for(staff: StaffUser, layout: str = "editorial_right") -> HeroSlide:
    product, _image = saved_image()
    return catalog_hero.create_slide(product, layout=layout, actor=staff)


def start(client: APIClient, **body: Any) -> Any:
    return client.post(f"{ADMIN}scenes/hero-pictures/", body, format="json")


def run_and_poll(client: APIClient, job_id: int) -> dict[str, Any]:
    scene_services.run(job_id)
    body: dict[str, Any] = client.get(f"{ADMIN}scenes/jobs/{job_id}/").json()
    return body


def test_a_picture_is_made_for_the_slides_layout_and_used_as_its_draft(
    staff_client: APIClient, staff: StaffUser, ai_on: SceneSettings, django_capture_on_commit_callbacks: Any
) -> None:
    slide = slide_for(staff)
    image = slide.product.images.get()
    response = start(staff_client, slide_id=slide.pk, shape="desktop", template_id=template("marble").pk)
    assert response.status_code == 202, response.json()
    job_id = response.json()["id"]
    assert response.json()["kind"] == "hero"
    assert response.json()["hero"] == {
        "slide_id": slide.pk,
        "shape": "desktop",
        "layout": "editorial_right",
        "image_id": image.pk,
    }
    again = start(staff_client, slide_id=slide.pk, shape="desktop", custom_prompt="Marmar ustida")
    assert again.status_code == 200 and again.json()["id"] == job_id  # one picture of a shape per slide
    phone = start(staff_client, slide_id=slide.pk, shape="mobile", template_id=template("marble").pk)
    assert phone.status_code == 202 and phone.json()["id"] != job_id  # the other shape is its own job

    body = run_and_poll(staff_client, job_id)
    assert body["state"] == "succeeded", body
    assert body["result"]["url"].endswith(".webp")
    assert 0.0 < body["result"]["product_box"][0] < body["result"]["product_box"][2] < 0.46  # on the left
    job = SceneJob.objects.get(pk=job_id)
    assert job.cost_usd > 0 and job.usage["image_calls"] >= 1
    with default_storage.open(str(job.candidate.name)) as handle, Image.open(BytesIO(handle.read())) as made:
        assert made.size == (1600, 1280)
    # Nothing is on the slide until staff use the picture.
    assert not HeroSlideContent.objects.get(slide=slide).image

    with django_capture_on_commit_callbacks(execute=True):
        used = staff_client.post(f"{ADMIN}scenes/jobs/{job_id}/hero/", format="json")
    assert used.status_code == 200, used.json()
    assert used.json()["job"]["outcome"] == "accepted" and used.json()["job"]["result"]["url"] is None
    draft = HeroSlideContent.objects.get(slide=slide, stage="draft")
    assert str(draft.image.name).startswith(f"hero/{slide.pk}/") and default_storage.exists(
        str(draft.image.name)
    )
    assert (draft.image_width, draft.image_height) == (1600, 1280)
    assert HeroSlide.objects.get(pk=slide.pk).status == "draft"  # publishing stays a person's step
    assert missing_names(default_storage) == []  # the job's candidate is gone and no name is left behind
    audit = AuditEntry.objects.get(action="assistant.hero_picture_used")
    assert audit.entity_id == str(slide.pk) and audit.after == {
        "job_id": job_id,
        "shape": "desktop",
        "layout": "editorial_right",
    }
    stored = AuditEntry.objects.filter(action="hero_slide.picture_set").latest("id").after or {}
    assert stored["source"] == "ai"
    twice = staff_client.post(f"{ADMIN}scenes/jobs/{job_id}/hero/", format="json")
    assert twice.status_code == 409 and twice.json()["code"] == "scene_job_not_ready"


def test_requests_are_checked(staff_client: APIClient, staff: StaffUser, ai_on: SceneSettings) -> None:
    slide = slide_for(staff)
    marble = template("marble").pk
    other_product, other_image = saved_image()
    studio = template("studio-ivory").pk  # a studio template builds no AI scene
    cases: list[tuple[dict[str, Any], str]] = [
        ({"slide_id": 999_999, "shape": "desktop", "template_id": marble}, "slide_id"),
        ({"slide_id": slide.pk, "shape": "poster", "template_id": marble}, "shape"),
        ({"slide_id": slide.pk, "shape": "desktop"}, "template_id"),
        ({"slide_id": slide.pk, "shape": "desktop", "template_id": studio}, "template_id"),
        (
            {"slide_id": slide.pk, "shape": "desktop", "template_id": marble, "image_id": other_image.pk},
            "image_id",
        ),
    ]
    for body, field in cases:
        refused = start(staff_client, **body)
        assert refused.status_code == 400, body
        assert refused.json()["errors"][0]["field"] == field, refused.json()
    assert other_product.pk != slide.product_id and not SceneJob.objects.exists()
    ai_on.ai_enabled = False
    ai_on.save()
    off = start(staff_client, slide_id=slide.pk, shape="desktop", template_id=marble)
    assert off.status_code == 409 and off.json()["code"] == "scene_ai_disabled"


def test_a_photo_replaced_or_a_slide_deleted_meanwhile_fails_the_job(
    staff_client: APIClient, staff: StaffUser, ai_on: SceneSettings
) -> None:
    slide = slide_for(staff)
    marble = template("marble").pk
    job_id = start(staff_client, slide_id=slide.pk, shape="desktop", template_id=marble).json()["id"]
    first = slide.product.images.get()
    catalog_services.add_image(slide.product_id, photo_bytes((300, 280, 560, 990)), actor=None)
    catalog_services.delete_image(slide.product_id, first.pk, actor=None)
    body = run_and_poll(staff_client, job_id)
    assert body["state"] == "failed" and body["error"]["code"] == "scene_source_changed"

    gone = slide_for(staff)
    job_id = start(staff_client, slide_id=gone.pk, shape="mobile", template_id=marble).json()["id"]
    catalog_hero.delete_slide(gone.pk, actor=staff)
    body = run_and_poll(staff_client, job_id)
    assert body["state"] == "failed" and body["error"]["code"] == "hero_slide_unavailable"


def test_a_hero_picture_is_not_a_product_scene(
    staff_client: APIClient, staff: StaffUser, ai_on: SceneSettings
) -> None:
    slide = slide_for(staff)
    job_id = start(
        staff_client, slide_id=slide.pk, shape="desktop", template_id=template("marble").pk
    ).json()["id"]
    run_and_poll(staff_client, job_id)
    accepted = staff_client.post(f"{ADMIN}scenes/jobs/{job_id}/accept/", {}, format="json")
    assert accepted.status_code == 409 and accepted.json()["code"] == "scene_job_not_ready"
    image = slide.product.images.get()
    as_scene = staff_client.post(
        f"{ADMIN}products/{slide.product_id}/images/{image.pk}/scenes/", {"kind": "hero"}, format="json"
    )
    assert as_scene.status_code == 400
    discarded = staff_client.post(f"{ADMIN}scenes/jobs/{job_id}/discard/", format="json")
    assert discarded.status_code == 200 and discarded.json()["outcome"] == "discarded"
