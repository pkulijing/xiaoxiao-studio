"""图片编辑的统一模型入口；换头只选择编辑任务配置。"""

from pathlib import Path

from minimax.h3_image_workflow import H3ImageWorkflow
from minimax.moss_edit import MossEdit
from minimax.portrait_edit import PortraitEdit

IDENTITY_PROMPT = (
    "Use the person in Picture 1 as the identity reference for a newly generated image. "
    "Preserve their recognizable facial identity, facial structure, eye shape, nose, mouth, "
    "jawline and distinctive facial features. The reference provides identity only; "
    "recreate clothing, pose, framing and environment according to the scene below. "
    "Render the person naturally within the new scene with coherent lighting, perspective "
    "and anatomy. Output one coherent image of the same person.\nScene: "
)

HEAD_SWAP_PROMPT = (
    "Replace the entire head of the person in Picture 1 with the identity from "
    "Picture 2, including face, hair and head shape. Preserve the body, pose, "
    "clothing, background, lighting and composition of Picture 1. Match the "
    "head angle, scale and skin tone naturally. Do not copy the pose, clothing "
    "or background from Picture 2. Output one coherent image without duplicates."
)


class ImageEditor:
    def __init__(self, repo_root: Path):
        self.repo_root = repo_root

    def build(
        self,
        *,
        model,
        image,
        reference=None,
        prompt,
        target_size=(1024, 1024),
        input_size=None,
        reference_size=None,
        seed=42,
        fast=True,
        self_correction=False,
        prefix,
        task="edit",
    ):
        if task not in {"edit", "identity", "head_swap"}:
            raise ValueError("不支持的图片编辑任务")
        if model not in {"qwen", "moss", "h3_image", "sensenova"}:
            raise ValueError("编辑模型必须选择千问、MOSS、H3-Image 或 SenseNova")
        if model == "sensenova" and task == "head_swap":
            raise ValueError("SenseNova 未接入独立换头")
        if task == "identity":
            if reference is not None or not prompt.strip():
                raise ValueError("身份参考需要单张人像和新画面描述")
            prompt = IDENTITY_PROMPT + prompt.strip()
        if task == "head_swap":
            if reference is None:
                raise ValueError("换头需要底图和身份参考图")
            if model == "qwen":
                return PortraitEdit.for_head_swap(
                    self.repo_root,
                    image=image,
                    reference=reference,
                    prompt=prompt.strip(),
                    seed=seed,
                    fast=fast,
                    filename_prefix=prefix,
                ).build()
            prompt = HEAD_SWAP_PROMPT + ("\n" + prompt.strip() if prompt.strip() else "")
        width, height = target_size
        if model == "sensenova":
            from minimax.sensenova_workflow import SenseNovaWorkflow

            return SenseNovaWorkflow(
                prompt=prompt.strip(),
                image=image,
                reference=reference,
                width=width,
                height=height,
                preserve_input_aspect=task != "identity",
                seed=seed,
                fast=fast,
                self_correction=self_correction,
                filename_prefix=prefix,
            ).build()
        if model == "h3_image":
            return H3ImageWorkflow(
                self.repo_root,
                image=image,
                reference=reference,
                prompt=prompt.strip(),
                width=width,
                height=height,
                preserve_input_aspect=task != "identity",
                seed=seed,
                filename_prefix=prefix,
            ).build()
        if model == "moss":
            return MossEdit(
                **({"input_size": input_size} if task == "identity" else {}),
                image=image,
                reference=reference,
                reference_size=reference_size,
                prompt=prompt.strip(),
                width=width,
                height=height,
                seed=seed,
                filename_prefix=prefix,
            ).build()
        return PortraitEdit(
            **({"reference_only": True} if task == "identity" else {}),
            image=image,
            reference=reference,
            prompt=prompt.strip(),
            aspect_ratio=width / height,
            seed=seed,
            fast=fast,
            proportion_guard=None,
            filename_prefix=prefix,
        ).build()
