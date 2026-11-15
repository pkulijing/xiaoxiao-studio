---
license: apache-2.0
base_model: OpenMOSS-Team/MOSS-Image-SFT
library_name: comfyui
tags:
- lora
- image-editing
- moss-image
- comfyui
- ml-intern
---

[![Built with ML Intern](https://huggingface.co/datasets/huggingface/badges/resolve/main/built-with-ml-intern-sm.svg)](https://hf.co/chat?mode=ml-intern)
<a href="https://hf.co/chat?mode=ml-intern&prompt=start%20finetuning%20more%20with%20this%20model%20https%3A%2F%2Fhuggingface.co%2Fakhaliq%2FMOSS-Image-Edit-HQ"><img src="https://huggingface.co/akhaliq/MOSS-Image-Edit-HQ/resolve/main/assets/train-your-own-model.svg" alt="Train your own model here" width="300"></a>

# MOSS-Image-Edit-HQ

> **✅ Recommended checkpoint: `armV5`.** Full scene captions, masked loss +
> `inverted_mask_prior`, preservation contracts, and a 256-token reference
> budget. Download:
> [`weights/armV5/armV5.safetensors`](https://huggingface.co/akhaliq/MOSS-Image-Edit-HQ/blob/main/weights/armV5/armV5.safetensors)
> (ai-toolkit format, loads natively in ComfyUI) ·
> [`armV5-moss-edit-lora.safetensors`](https://huggingface.co/akhaliq/MOSS-Image-Edit-HQ/blob/main/armV5-moss-edit-lora.safetensors)
> (ComfyUI plugin format) · Try the
> [demo Space](https://huggingface.co/spaces/akhaliq/moss-image-edit-hq-demo)
> (Quality + 8-step Fast modes) · Grids below, judge them yourself.
>
> *v6 (`armV6`) was an experimental iteration — Fibo-form captions + a VibeEdit
> region-weighted loss. In head-to-head evals it did **not** improve over v5:
> same outcomes on color/clothing/prop edits, but it introduced subtle color
> casts (washed/pink faces, orange skin tints) and regressed an object-addition
> case. It's kept in `weights/armV6/` for transparency, but **armV5 is the
> cleaner recommendation.** v6 vs Fibo 2.0: [700s](eval/fibo_vs_armv6.jpg),
> [800s](eval/fibo_vs_armv6_800s.jpg) · v5 vs Fibo 2.0:
> [700s](eval/fibo_vs_armv5_700s.jpg), [800s](eval/fibo_vs_armv5_800s.jpg).*

An open effort to build an instruction-based **image-editing LoRA** for
[OpenMOSS-Team/MOSS-Image-SFT](https://huggingface.co/OpenMOSS-Team/MOSS-Image-SFT)
that beats [chinoll/Moss-Image-Edit](https://huggingface.co/chinoll/Moss-Image-Edit)
on quality — every experiment, checkpoint, and side-by-side published,
including the ones that lost.

*An unofficial community fine-tune of MOSS-Image-SFT. Not an official
OpenMOSS-Team model, and not affiliated with or endorsed by OpenMOSS.*

## Showcase

Watch v5 edit — before → after, with the instruction on each:

<video src="https://huggingface.co/akhaliq/MOSS-Image-Edit-HQ/resolve/main/videos/v5_showcase.mp4" controls muted loop style="max-width:100%"></video>

Every edit here is a real instruction on a real photo, run through the
demo's exact settings (50 steps, CFG 3). The full side-by-side eval grids
that used to live on this card:
[akhaliq/wiki-eval-images](https://huggingface.co/datasets/akhaliq/wiki-eval-images).

## Use in ComfyUI

### Option A — native ComfyUI (recommended, no conversion)

ComfyUI merged native MOSS-Image Edit support
([PR #17296](https://github.com/Comfy-Org/ComfyUI/pull/17296), Oct 22) —
it loads **ai-toolkit-format edit LoRAs directly**, which is exactly our
checkpoint format:

1. Update ComfyUI **past v0.42.1** (master/nightly — the PR merged after the tag).
2. Drop `weights/armV6/armV6.safetensors` into `ComfyUI/models/loras/`
   (no conversion, no rename needed).
3. Standard **LoRA loader** after Load Diffusion Model (MOSS-Image single-file
   weights from [Comfy-Org/MOSS-Image](https://huggingface.co/Comfy-Org/MOSS-Image)).
4. Encode with the experimental **Text Encode MOSS-Image Edit** node:
   connect VAE + reference images, set **`edit_format = ai-toolkit`**
   (that's our training layout — `index_timestep_zero_isolated` with KV cache;
   chinoll's LoRA uses the `Moss-Image-Edit` option instead).
5. References are downscaled to ≤384×384 automatically; 50 steps, CFG 3,
   Euler, SLG layer 22.

**"Where is the workflow?"** (native path): after updating, open
**Workflow → Browse Templates → MOSS-Image Edit** (the built-in template
ships with the merged support), then drop the LoRA into its LoRA-loader
node and set `edit_format = ai-toolkit`. No template in your build? The
graph is minimal: Load Diffusion Model → LoRA loader → VAE loader →
**Text Encode MOSS-Image Edit** (positive + negative, references connected)
→ KSampler → VAE Decode → Save.

### Option B — Chenkin-x plugin (moss-edit-lora format, chinoll-compatible)

Use the **`armV5-moss-edit-lora.safetensors`** file (root of this repo) —
it's in the **`moss-edit-lora` format that
[chinoll/Moss-Image-Edit](https://huggingface.co/chinoll/Moss-Image-Edit)
ships**, so it's a **drop-in replacement for chinoll's adapter**: any ComfyUI
workflow built for chinoll's LoRA (including the example workflows in
[Chenkin-x/ComfyUI-Moss-Image-Edit](https://github.com/Chenkin-x/ComfyUI-Moss-Image-Edit))
runs ours by just swapping the file.

1. Install the plugin (ComfyUI Manager → search "Moss-Image-Edit", or
   `git clone https://github.com/Chenkin-x/ComfyUI-Moss-Image-Edit` into
   `ComfyUI/custom_nodes/`). **Tested baseline: ComfyUI v0.42.3** — other
   versions can hit a `'MOSSImage' object has no attribute 'pe_embedder'`
   error in the plugin's **Apply MOSS Edit** node; that's a plugin/core
   version issue (not the LoRA), so match v0.42.3 or report it to the plugin.
2. Base model: [OpenMOSS-Team/MOSS-Image-SFT](https://huggingface.co/OpenMOSS-Team/MOSS-Image-SFT)
   (+ the Qwen3.5 text encoder and Flux2 VAE the plugin's README lists).
3. Drop `armV5-moss-edit-lora.safetensors` into
   **`ComfyUI/models/model_patches/`** (NOT `models/loras/`).
4. **Download a ready workflow from this repo** (our LoRA filename and the
   recommended settings are already filled in — no setup to figure out):
   - [workflows/armV5_workflow_single.json](https://huggingface.co/akhaliq/MOSS-Image-Edit-HQ/blob/main/workflows/armV5_workflow_single.json)
     — single reference (most edits)
   - [workflows/armV5_workflow_multi.json](https://huggingface.co/akhaliq/MOSS-Image-Edit-HQ/blob/main/workflows/armV5_workflow_multi.json)
     — up to 4 reference images

   These are the same `moss-edit-lora` plugin workflow chinoll uses, with our
   file already wired in — everything you need is in this repo.

**Recommended settings** (what our evals and demo use): flow-matching Euler
sampler, **shift 5.0**, **50 steps**, **CFG 3.0**, reference at source
resolution, output up to 1024px. For edits that land too weak, raise CFG to
3.5–4.

## Faster editing with the 8-step speed LoRA

Stack this LoRA with the community
[8-step DMD speed LoRA](https://huggingface.co/lodestones/MOSS-Image-SFT-8-steps-dmd)
for ~6× faster edits. It's a **separate** speed LoRA — keep the edit LoRA at
full quality and add speed on top.

**In ComfyUI** (native path):

1. `weights/armV5/armV5.safetensors` in `models/loras/` (the edit LoRA).
2. `lora.safetensors` from the DMD repo in `models/loras/` (the speed LoRA).
3. Chain **two LoRA loaders** after Load Diffusion Model: edit LoRA
   (strength 1.0) → DMD speed LoRA (strength 1.0).
4. Sample at **8 steps, CFG 1**, Euler / simple scheduler.

**Quality vs speed (honest verdict):** the **50-step Quality pass wins
clearly on final edits.** At 8 steps the stack visibly softens — object
additions weaken (the cat barely lands) and color containment degrades (a red
cast creeps in). Use the 8-step stack for **drafts and iteration**, and
50 steps CFG 3 for **final/surgical edits**. The grid below is the honest
comparison — input → 50 steps → 8 steps:

![50-step vs 8-step comparison](eval/8step_vs_50step.jpg)

The demo Space has both modes side by side so you can judge the trade yourself.

## FAQ

- **Can I run this on 6 GB VRAM?** No. The pipeline needs ~20 GB+ (bf16).
  Community int8/convrot MOSS builds get lower, but not to 6 GB.
- **Does it work on MOSS-Image-Base or Kromoss?** It's trained on **SFT**;
  the native ComfyUI path (Option A) is the reliable one. Base/Kromoss
  compatibility is unverified — if the ModelPatchLoader crashes on Base,
  that's why.
- **Can it relight a scene without changing the people?** Yes — dramatic
  relighting is one of its strengths (see the lighting row in the grids).
  For an overexposed photo, try "fix the overexposed lighting, natural
  balanced exposure, keep everything else the same" at CFG 3.5.
- **Combining photos (multi-reference compositing)** — limited. v4 is trained
  on single-reference edit pairs; the architecture accepts up to 4
  references, but putting a person/object from one photo into another is a
  compositing task it wasn't trained for (a v5 direction).
- **Colors come out more saturated than the source** — a known v3 trait
  (thanks [@maryann088](https://huggingface.co/maryann088) for the report).
  v4 (in training) directly targets it: masked loss keeps unedited regions
  pixel-identical to the source, including their color.

## Troubleshooting

- **"Load Model Patch failed"** → the LoRA is in the wrong folder. It goes in
  `ComfyUI/models/model_patches/`, **not** `models/loras/`.
- **Nodes won't load / "requires 0.42.3"** → upgrade ComfyUI to 0.42.3+.
- **Edits too weak** → raise steps to 50 and CFG to 3.5–4; make sure the
  ModelPatch strength is 1.0.

## Status

**Latest: armV5 is the recommended checkpoint.** v6 is kept as an
experimental iteration (see the note above — it did not improve over v5).
Try it in the [demo Space](https://huggingface.co/spaces/akhaliq/moss-image-edit-hq-demo).

| Version | Recipe | Result |
|---|---|---|
| **v1** | warm-start + from-scratch, molbal multi-reference data, 1024px | ❌ Lost the eval gate — chinoll preserves identity better. Kept for reproducibility. |
| **v2 (armV2-lo)** | warm-start, OmniEdit surgical data, lr 1e-5, 300 steps | Superseded by v3. |
| **v3 (armV3)** | continue from armV2-lo, **ConceptEdit-12M** surgical data (quality + purity filtered, 6,000 rows), lr 1e-5, 700 steps | Superseded by v4. |
| **v4 (armV4)** | continue from armV3, removal+facial+env/style data (4,644 rows) with edit-region masks, **masked loss + `inverted_mask_prior`**, preservation-contract captions, lr 1e-5, 1,000 steps | Superseded by v5. |
| **v5 (armV5)** | continue from armV4, 5,644 rows (removal/facial/env-style/text) with **full scene captions**, pixel-diff masks, masked loss, **256-token ref budget**, lr 1e-5, 1,200 steps | Superseded by v6. |
| **v6 (armV6)** | continue from armV5, same data with **Fibo target-state captions** (isolated `edit_instruction` + fidelity rule), **VibeEdit region-weighted loss** (`mask_min_value` 0.3), lr 1e-5, 1,000 steps | Experimental — did not improve over v5 (subtle color casts + a regressed object-add); kept for transparency, **not** the recommendation. |

Older eval grids (v1, v2): [akhaliq/moss-edit-hq-eval](https://huggingface.co/datasets/akhaliq/moss-edit-hq-eval).

## Artifacts

- `weights/armV6/` — v6 LoRA checkpoints (495 MB each, peft format): final +
  step-250/500/750, samples, config.
- `armV6-moss-edit-lora.safetensors` — v6 in ComfyUI `moss-edit-lora` format.
- `weights/armV5/`, `armV5-moss-edit-lora.safetensors` — the v5 checkpoint
  (full-scene-caption arm), kept for comparison.
- `weights/armV4/`, `armV4-moss-edit-lora.safetensors` — the v4 checkpoint
  (masked-loss arm), kept for comparison.
- `weights/armV3/`, `armV3-moss-edit-lora.safetensors` — the v3 checkpoint
  (ConceptEdit surgical arm), kept for comparison.
- `workflows/` — ready ComfyUI workflows with the LoRA filename and settings filled in.
- `eval/real_grid_v3.jpg` — the portrait head-to-head grid.
- `training/` — everything needed to reproduce: ai-toolkit arm configs,
  adapters/converters, training/eval orchestrators, dataset builders.
  Training runs on [ostris/ai-toolkit](https://github.com/ostris/ai-toolkit)
  @ `14f8f95` (`moss_image` arch, edit mode + KV cache, single GPU per arm).
- Training data:
  [akhaliq/moss-image-edit-conceptedit-packed](https://huggingface.co/datasets/akhaliq/moss-image-edit-conceptedit-packed)
  (6,000 ConceptEdit-12M surgical rows, quality + purity filtered, TAR shards).
- Live training metrics:
  [trackio dashboard](https://huggingface.co/spaces/akhaliq/moss-image-edit-hq-trackio).

## Notes for reproducing

- chinoll's adapter uses split q/k/v LoRA keys; ai-toolkit's MOSS transformer
  fuses qkv. `training/convert_chinoll_adapter.py` converts with an *exact*
  rank-192 block-diag fusion (verified 336/336 tensor match) — warm-starting
  at rank 64 would silently truncate. The reverse
  (`training/convert_to_moss_format.py`) converts our checkpoints back to
  ComfyUI `moss-edit-lora` format.
- v3 warm-starts from armV2-lo (`INIT_LORA`) rather than chinoll — building on
  v2's verified atmosphere/style gains while retraining on ConceptEdit data.
- The v3 dataset filters surgical rows for **local-edit purity** (reject rows
  where source↔target differ on >65% of pixels) — OmniEdit-style global tonal
  shifts in training targets are what teach edit models to darken/re-tone
  whole images. env/style categories are exempt (global change is their point).
- Gradient checkpointing is **required** at 1024px.
- Keep the text encoder frozen (OpenMOSS guidance).

## Credits

- [OpenMOSS-Team/MOSS-Image-SFT](https://huggingface.co/OpenMOSS-Team/MOSS-Image-SFT)
  (Apache-2.0) — base model; [technical report](https://arxiv.org/abs/2610.23374).
- [chinoll/Moss-Image-Edit](https://huggingface.co/chinoll/Moss-Image-Edit) —
  the LoRA to beat and our original warm-start init.
- [ostris/ai-toolkit](https://github.com/ostris/ai-toolkit) — training framework.
- [inclusionAI/ConceptEdit-12M](https://huggingface.co/datasets/inclusionAI/ConceptEdit-12M)
  (Apache-2.0) — v3 training data ([paper](https://arxiv.org/abs/2608.16812)).
- [TIGER-Lab/OmniEdit-Filtered-1.2M](https://huggingface.co/datasets/TIGER-Lab/OmniEdit-Filtered-1.2M)
  (MIT) — v1/v2 training/eval data.
- [gaunernst/pexels-portrait](https://huggingface.co/datasets/gaunernst/pexels-portrait)
  — portrait eval images (Pexels license).
