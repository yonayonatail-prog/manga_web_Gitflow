import os
import io
import base64
import requests
import torch
from PIL import Image
import runpod
from diffusers import QwenImageEditPlusPipeline
from diffusers.utils import load_image

MODEL_ID = os.getenv("MODEL_ID", "Qwen/Qwen-Image-Edit-2511")
QUANTIZE_4BIT = os.getenv("QUANTIZE_4BIT", "false").lower() == "true"

print(f"Loading pipeline for {MODEL_ID} (4-bit: {QUANTIZE_4BIT})...")

try:
    if QUANTIZE_4BIT:
        from diffusers.quantizers import PipelineQuantizationConfig
        quant_config = PipelineQuantizationConfig(
            quant_backend="bitsandbytes_4bit",
            quant_kwargs={
                "load_in_4bit": True,
                "bnb_4bit_quant_type": "nf4",
                "bnb_4bit_compute_dtype": torch.bfloat16,
            },
            components_to_quantize=["transformer"]
        )
        pipe = QwenImageEditPlusPipeline.from_pretrained(
            MODEL_ID,
            quantization_config=quant_config,
            torch_dtype=torch.bfloat16
        )
        pipe.enable_model_cpu_offload()
    else:
        pipe = QwenImageEditPlusPipeline.from_pretrained(
            MODEL_ID,
            torch_dtype=torch.bfloat16
        )
        if torch.cuda.is_available():
            pipe.to("cuda")
        pipe.set_progress_bar_config(disable=True)
    print("Pipeline loaded successfully.")
except Exception as e:
    print(f"Warning: Pipeline load failed during startup (will lazy-load in handler if needed): {e}")
    pipe = None


def decode_image(img_input):
    """URLまたはBase64文字列からPIL.Imageにデコード"""
    if isinstance(img_input, str):
        if img_input.startswith("http://") or img_input.startswith("https://"):
            resp = requests.get(img_input, timeout=30)
            resp.raise_for_status()
            return Image.open(io.BytesIO(resp.content)).convert("RGB")
        elif img_input.startswith("data:image"):
            # data:image/png;base64,xxxx
            header, base64_data = img_input.split(",", 1)
            raw = base64.b64decode(base64_data)
            return Image.open(io.BytesIO(raw)).convert("RGB")
        else:
            raw = base64.b64decode(img_input)
            return Image.open(io.BytesIO(raw)).convert("RGB")
    raise ValueError("Unsupported image input format. Provide a URL or base64 string.")


def encode_image(img, format="PNG"):
    """PIL.ImageをBase64文字列にエンコード"""
    buf = io.BytesIO()
    img.save(buf, format=format)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def handler(job):
    job_input = job.get("input", {})
    if not job_input:
        return {"error": "Missing 'input' field in request payload."}

    prompt = job_input.get("prompt", "")
    if not prompt:
        return {"error": "Missing 'prompt' field in input."}

    # 入力画像（単一画像または複数画像に対応）
    raw_images = job_input.get("image") or job_input.get("images")
    if not raw_images:
        return {"error": "Missing 'image' or 'images' in input."}

    if not isinstance(raw_images, list):
        raw_images = [raw_images]

    try:
        pil_images = [decode_image(img) for img in raw_images]
    except Exception as e:
        return {"error": f"Failed to decode input images: {str(e)}"}

    negative_prompt = job_input.get("negative_prompt", " ")
    true_cfg_scale = float(job_input.get("true_cfg_scale", 4.0))
    steps = int(job_input.get("num_inference_steps", 35))
    seed = job_input.get("seed")

    generator = None
    if seed is not None:
        generator = torch.manual_seed(int(seed))

    try:
        with torch.inference_mode():
            output = pipe(
                image=pil_images,
                prompt=prompt,
                negative_prompt=negative_prompt,
                true_cfg_scale=true_cfg_scale,
                num_inference_steps=steps,
                num_images_per_prompt=1,
                generator=generator
            )

        res_img = output.images[0]
        output_format = job_input.get("format", "PNG").upper()
        b64_str = encode_image(res_img, format=output_format)

        return {
            "status": "success",
            "image_base64": f"data:image/{output_format.lower()};base64,{b64_str}",
            "width": res_img.width,
            "height": res_img.height
        }

    except Exception as e:
        return {"error": f"Inference execution failed: {str(e)}"}


if __name__ == "__main__":
    runpod.serverless.start({"handler": handler})
