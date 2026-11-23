"""图片编辑的统一模型入口；换头只选择编辑任务配置。"""

from pathlib import Path

from minimax.h3_image_workflow import H3ImageWorkflow
from minimax.moss_edit import MossEdit
from minimax.portrait_edit import PortraitEdit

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
        reference_size=None,
        seed=42,
        fast=True,
        prefix,
        task="edit",
    ):
        if task not in {"edit", "head_swap"}:
            raise ValueError("不支持的图片编辑任务")
        if model not in {"qwen", "moss", "h3_image"}:
            raise ValueError("编辑模型必须选择千问、MOSS 或 H3-Image")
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
        if model == "h3_image":
            return H3ImageWorkflow(
                self.repo_root,
                image=image,
                reference=reference,
                prompt=prompt.strip(),
                width=width,
                height=height,
                seed=seed,
                filename_prefix=prefix,
            ).build()
        if model == "moss":
            return MossEdit(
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
            image=image,
            reference=reference,
            prompt=prompt.strip(),
            aspect_ratio=width / height,
            seed=seed,
            fast=fast,
            proportion_guard=None,
            filename_prefix=prefix,
        ).build()
