"""首选 Orpheus 节点的本地适配：CPU 缓存、按需 GPU、错误直报。"""

import json
from pathlib import Path

from ._minimax_orpheus import MAX_TEXT, decode_codebooks, local_paths, split_text


def adapt_nodes(base_loader, base_generate):
    class LocalOrpheusLoader(base_loader):
        @classmethod
        def INPUT_TYPES(cls):
            config = json.loads(Path(__file__).with_name(".minimax-local.json").read_text())
            return {
                "required": {
                    "snac_model_path": ("STRING", {"default": config["snac_path"]}),
                    "orpheus_model_path": ("STRING", {"default": config["model_path"]}),
                }
            }

        def load_models(self, snac_model_path, orpheus_model_path):
            import torch
            from snac import SNAC
            from transformers import AutoModelForCausalLM, AutoTokenizer

            model_path, codec_path = local_paths(orpheus_model_path, snac_model_path)
            # 显式从本地 config/state 构造，加载路径不进入 Hub API。
            codec = SNAC.from_config(str(codec_path / "config.json"))
            codec.load_state_dict(
                torch.load(codec_path / "pytorch_model.bin", map_location="cpu", weights_only=True)
            )
            model = AutoModelForCausalLM.from_pretrained(
                str(model_path),
                dtype=torch.bfloat16,
                local_files_only=True,
                attn_implementation="sdpa",
            ).eval()
            tokenizer = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True)
            return ((codec.eval(), model, tokenizer, "cpu"),)

    class LocalOrpheusGenerate(base_generate):
        @classmethod
        def INPUT_TYPES(cls):
            inputs = super().INPUT_TYPES()
            inputs["required"]["voice"] = (["baddy"], {"default": "baddy"})
            inputs["optional"] = {"seed": ("INT", {"default": 42, "min": 0, "max": 2**32 - 1})}
            return inputs

        def generate_speech(
            self,
            model,
            text,
            voice,
            element,
            element_position,
            temperature,
            top_p,
            repetition_penalty,
            max_new_tokens,
            seed=42,
        ):
            import comfy.model_management as mm
            import torch
            from transformers import StoppingCriteria, StoppingCriteriaList

            if not text.strip() or len(text) > MAX_TEXT:
                raise ValueError(f"请输入 1–{MAX_TEXT} 字符的英文台词")
            if voice != "baddy":
                raise ValueError("mOrpheus 使用 baddy 音色")
            if element != "none":
                tag = f"<{element}>"
                if element_position == "append":
                    text = f"{text} {tag}"
                elif element_position == "prepend":
                    text = f"{tag} {text}"
                elif element_position == "pipe":
                    text = text.replace("|", tag)
            codec, language_model, tokenizer, _ = model
            device = mm.get_torch_device()

            class Interrupt(StoppingCriteria):
                def __call__(self, input_ids, scores, **kwargs):
                    mm.throw_exception_if_processing_interrupted()
                    return False

            # 上游模型不在 ComfyUI ModelPatcher 中；只在队列内持有 GPU，finally 归还 CPU。
            mm.unload_all_models()
            mm.soft_empty_cache()
            devices = [device.index or 0] if device.type == "cuda" else []
            try:
                codec.to(device)
                language_model.to(device)
                samples = []
                with torch.inference_mode(), torch.random.fork_rng(devices=devices):
                    torch.manual_seed(seed)
                    for chunk in split_text(text):
                        mm.throw_exception_if_processing_interrupted()
                        ids, mask = self.process_prompt(chunk, voice, tokenizer, device)
                        generated = language_model.generate(
                            input_ids=ids,
                            attention_mask=mask,
                            max_new_tokens=max_new_tokens,
                            do_sample=True,
                            temperature=temperature,
                            top_p=top_p,
                            repetition_penalty=repetition_penalty,
                            eos_token_id=128258,
                            pad_token_id=128258,
                            stopping_criteria=StoppingCriteriaList([Interrupt()]),
                        )
                        tokens = generated[0, ids.shape[1] :].tolist()
                        if 128258 not in tokens:
                            raise RuntimeError(
                                "生成达到 token 上限但台词尚未结束，请缩短台词或提高上限"
                            )
                        codes = [
                            torch.tensor(row, device=device).unsqueeze(0)
                            for row in decode_codebooks(tokens)
                        ]
                        audio = codec.decode(codes).detach().float().cpu().reshape(1, 1, -1)
                        if not torch.isfinite(audio).all() or audio.abs().max() < 1e-5:
                            raise RuntimeError("解码结果无效或静音")
                        samples.append(audio)
                return ({"waveform": torch.cat(samples, dim=-1), "sample_rate": 24000},)
            finally:
                language_model.to("cpu")
                codec.to("cpu")
                mm.soft_empty_cache()

    return {"OrpheusModelLoader": LocalOrpheusLoader, "OrpheusGenerate": LocalOrpheusGenerate}
