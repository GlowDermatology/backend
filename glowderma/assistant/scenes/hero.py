"""Hero slide pictures: one product in a scene, composed so the website can lay the slide's text over it.

Shapes. A slide has a 5:4 picture (computers and tablets) and a 4:5 one for phones (``catalog.hero``). Both
are ratios the image models make themselves, so nothing is cropped after the scene is built: the canvas the
model receives is the picture.

Where things go. Each layout keeps one part of the frame calm for the text and stands the product in the
rest (:data:`FRAMES`, shares of the frame): beside the text for the editorial and clinical layouts, in the
middle above a calm foot for the spotlight, and in the upper part of every phone picture (the phone's text
starts over the picture's faded foot). The product stays inside the middle band a 3:2 crop keeps, because the
website shows the 5:4 picture at 3:2 on tablets.

The rule is the scenes' own (:mod:`.pipeline`, :func:`.banner.build_around`): the model never redraws the
product. It is cut out of its own photo, placed on our canvas, the model builds the scene around it and the
product's own pixels are pasted back; a model that moved or restyled it is caught and tried again.

No database: :mod:`.hero_jobs` drives it.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image

from glowderma.core import compose, enums
from glowderma.integrations.llm.ports import GenerationRequest

from . import banner, pipeline, prompts
from .templates import Template

DESKTOP = enums.HeroImageShape.DESKTOP.value
MOBILE = enums.HeroImageShape.MOBILE.value


@dataclass(frozen=True, slots=True)
class Frame:
    """A picture's canvas and where its product stands: ``left``-``right`` and ``top``-``baseline`` bound the
    product's area, ``height`` is how tall the product is drawn, all as shares of the canvas; ``calm`` names
    the part kept empty for the text."""

    ratio: str
    size: tuple[int, int]
    left: float
    right: float
    top: float
    baseline: float
    height: float
    calm: str


DESKTOP_SIZE = (1600, 1280)
MOBILE_SIZE = (1024, 1280)
_BESIDE = {"top": 0.14, "baseline": 0.85, "height": 0.62}
FRAMES: dict[tuple[str, str], Frame] = {
    (DESKTOP, enums.HeroLayout.EDITORIAL_LEFT.value): Frame(
        ratio="5:4", size=DESKTOP_SIZE, left=0.56, right=0.94, calm="left", **_BESIDE
    ),
    (DESKTOP, enums.HeroLayout.CLINICAL.value): Frame(
        ratio="5:4", size=DESKTOP_SIZE, left=0.56, right=0.94, calm="left", **_BESIDE
    ),
    (DESKTOP, enums.HeroLayout.EDITORIAL_RIGHT.value): Frame(
        ratio="5:4", size=DESKTOP_SIZE, left=0.06, right=0.44, calm="right", **_BESIDE
    ),
    (DESKTOP, enums.HeroLayout.SPOTLIGHT.value): Frame(
        ratio="5:4",
        size=DESKTOP_SIZE,
        left=0.30,
        right=0.70,
        top=0.10,
        baseline=0.70,
        height=0.54,
        calm="bottom",
    ),
}
PHONE = Frame(
    ratio="4:5", size=MOBILE_SIZE, left=0.18, right=0.82, top=0.07, baseline=0.60, height=0.48, calm="bottom"
)
REGISTER_WIDTH = 320
QA_SYSTEM = "You are a strict quality checker of images for a skincare shop's website."


def frame_of(shape: str, layout: str) -> Frame:
    """The frame of a picture; every phone picture is composed the same way, whatever the layout."""
    return PHONE if shape == MOBILE else FRAMES[(DESKTOP, layout)]


def plan(box: compose.Box, frame: Frame) -> compose.Box:
    """Where the product's box goes on the frame's canvas: on the baseline, centred in its area, as tall as
    the frame asks unless its area or the photo's own resolution (:data:`.banner.MAX_UPSCALE`) says less."""
    width, height = frame.size
    box_width, box_height = box[2] - box[0], box[3] - box[1]
    area_width = (frame.right - frame.left) * width
    scale = min(
        frame.height * height / box_height,
        (frame.baseline - frame.top) * height / box_height,
        area_width / box_width,
        banner.MAX_UPSCALE,
    )
    target_width, target_height = max(1, round(box_width * scale)), max(1, round(box_height * scale))
    x0 = round(frame.left * width + (area_width - target_width) / 2)
    baseline = round(frame.baseline * height)
    return (x0, baseline - target_height, x0 + target_width, baseline)


def with_product(
    cutout: banner.Cutout,
    frame: Frame,
    template: Template,
    providers: pipeline.Providers,
    config: pipeline.Config,
    usage: pipeline.Usage,
) -> banner.Result:
    """The product on the frame's canvas, the scene built around it, its own pixels pasted back."""
    width, height = frame.size
    target = plan(cutout.box, frame)
    layout = compose.Layout(
        width=width,
        height=height,
        scale=(target[3] - target[1]) / (cutout.box[3] - cutout.box[1]),
        box=target,
    )
    placed = compose.place(cutout.photo, cutout.mask, cutout.box, layout)
    scene = template.scene or pipeline.FALLBACK_SCENE
    reference = pipeline.reference_part(template) is not None

    def check(final: Image.Image) -> dict[str, bool]:
        answer = providers.content_model.generate(
            GenerationRequest(
                model=config.qa_model,
                system_instruction=QA_SYSTEM,
                prompt=prompts.HERO_QA_PROMPT,
                response_schema=prompts.HERO_QA_SCHEMA,
                images=(pipeline.image_part(final, 1024),),
                temperature=0.0,
                max_output_tokens=256,
                timeout_seconds=config.qa_timeout,
                max_retries=config.max_retries,
            ),
            api_key=providers.api_key,
        )
        usage.add_text(answer.input_tokens, answer.output_tokens)
        return {name: bool(answer.data.get(name)) for name in prompts.HERO_QA_FIELDS}

    return banner.build_around(
        placed,
        [target],
        ratio=frame.ratio,
        prompt=lambda stricter: prompts.hero_prompt(
            target,
            frame.size,
            frame.ratio,
            scene,
            config.style,
            calm=frame.calm,
            stricter=stricter,
            reference=reference,
        ),
        scene=prompts.bria_hero(scene, config.style, calm=frame.calm),
        template=template,
        finish=lambda whole: whole,
        check=check,
        fails=prompts.HERO_QA_FIELDS,
        providers=providers,
        config=config,
        usage=usage,
        register_width=REGISTER_WIDTH,
    )


__all__ = [
    "DESKTOP",
    "FRAMES",
    "MOBILE",
    "PHONE",
    "Frame",
    "frame_of",
    "plan",
    "with_product",
]
