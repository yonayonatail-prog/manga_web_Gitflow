"""Local LoRA training script for MangaGitflow using local kohya_ss and RTX 5060 Ti."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Train a character LoRA locally using kohya_ss.")
    parser.add_argument("--character", type=str, default="mio", help="Character ID (e.g. mio, emi, nagi)")
    parser.add_argument("--steps", type=int, default=600, help="Training steps")
    parser.add_argument("--rank", type=int, default=16, help="LoRA network rank/dim")
    parser.add_argument("--resolution", type=int, default=768, help="Training resolution (px)")
    parser.add_argument("--save-every", type=int, default=100, help="Save snapshot every N steps")
    parser.add_argument(
        "--base-model",
        type=Path,
        default=Path(r"C:\works\comfy\models\checkpoints\animagine-xl-3.1.safetensors"),
        help="Base SDXL model path",
    )
    parser.add_argument("--dataset-dir", type=Path, default=None, help="Dataset images dir")
    parser.add_argument("--output-name", type=str, default=None, help="Output LoRA name")
    parser.add_argument(
        "--deploy-dir",
        type=Path,
        default=Path(r"C:\works\comfy\models\loras"),
        help="ComfyUI loras directory to deploy model into",
    )
    parser.add_argument(
        "--kohya-dir",
        type=Path,
        default=Path(r"C:\kohya\kohya_ss"),
        help="Path to kohya_ss directory",
    )
    args = parser.parse_args()

    char_id = args.character
    output_name = args.output_name or f"{char_id}_sdxl_v1"
    repo_root = Path.cwd().resolve()

    dataset_dir = args.dataset_dir or (repo_root / "datasets" / f"character_{char_id}" / "images")
    if not dataset_dir.is_dir():
        print(f"Error: Dataset directory not found: {dataset_dir}")
        return 1

    images = list(dataset_dir.glob("*.png")) + list(dataset_dir.glob("*.jpg"))
    if not images:
        print(f"Error: No images found in {dataset_dir}")
        return 1

    print(f"=== Manga Gitflow Local LoRA Trainer ===")
    print(f"Character:   {char_id}")
    print(f"Dataset:     {dataset_dir} ({len(images)} images)")
    print(f"Base Model:  {args.base_model}")
    print(f"Output Name: {output_name}")
    print(f"Steps:       {args.steps} (Rank: {args.rank}, Res: {args.resolution}px)")
    print(f"Target GPU:  NVIDIA GeForce RTX 5060 Ti (8GB VRAM optimized)")
    print("=" * 40)

    if not args.base_model.is_file():
        print(f"Error: Base model not found at {args.base_model}")
        return 1

    # Prepare temp output dir
    temp_out_dir = repo_root / "build" / "characters" / char_id / "training_output"
    temp_out_dir.mkdir(parents=True, exist_ok=True)

    # Prepare dataset config JSON
    config_path = temp_out_dir / "dataset_config.json"
    dataset_config = {
        "general": {"caption_extension": ".txt"},
        "datasets": [
            {
                "resolution": args.resolution,
                "batch_size": 1,
                "enable_bucket": True,
                "subsets": [{"image_dir": str(dataset_dir), "num_repeats": 1}],
            }
        ],
    }
    config_path.write_text(json.dumps(dataset_config, indent=2, ensure_ascii=False), encoding="utf-8")

    # Command arguments for sdxl_train_network.py
    cmd = [
        "uv",
        "run",
        "python",
        "sd-scripts/sdxl_train_network.py",
        "--pretrained_model_name_or_path",
        str(args.base_model),
        "--dataset_config",
        str(config_path),
        "--network_module=networks.lora",
        "--network_train_unet_only",
        f"--network_dim={args.rank}",
        f"--network_alpha={args.rank}",
        "--optimizer_type=AdamW8bit",
        "--learning_rate=0.0001",
        "--lr_scheduler=constant",
        "--sdpa",
        "--gradient_checkpointing",
        "--cache_latents",
        "--cache_text_encoder_outputs",
        "--no_half_vae",
        "--mixed_precision=fp16",
        "--save_precision=fp16",
        "--max_data_loader_n_workers=0",
        f"--max_train_steps={args.steps}",
        f"--save_every_n_steps={args.save_every}",
        "--seed=42",
        "--save_model_as=safetensors",
        "--output_dir",
        str(temp_out_dir),
        "--output_name",
        output_name,
    ]

    print("\nStarting training in background with kohya_ss uv env...")
    ret = subprocess.run(cmd, cwd=args.kohya_dir)
    if ret.returncode != 0:
        print(f"\nTraining failed with return code {ret.returncode}")
        return ret.returncode

    final_safetensors = temp_out_dir / f"{output_name}.safetensors"
    if not final_safetensors.is_file():
        print(f"\nError: Result model not found: {final_safetensors}")
        return 1

    print("\nTraining completed successfully!")
    print(f"Generated LoRA: {final_safetensors} ({round(final_safetensors.stat().st_size / 1024**2, 2)} MB)")

    # 1. Deploy to ComfyUI models/loras
    if args.deploy_dir.is_dir():
        deployed_path = args.deploy_dir / f"{output_name}.safetensors"
        shutil.copy2(final_safetensors, deployed_path)
        print(f"[Asset Resolver] Deployed to ComfyUI: {deployed_path}")

    # 2. Deploy to build/characters/<id>/
    char_build_dir = repo_root / "build" / "characters" / char_id
    shutil.copy2(final_safetensors, char_build_dir / f"{output_name}.safetensors")
    print(f"[Manga Gitflow] Saved to character build: {char_build_dir / f'{output_name}.safetensors'}")

    # 3. Update character state.json
    state_file = char_build_dir / ".state.json"
    state_data = {}
    if state_file.is_file():
        try:
            state_data = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            state_data = {}
    state_data["lora"] = {
        "output_name": output_name,
        "file": f"{output_name}.safetensors",
        "rank": args.rank,
        "steps": args.steps,
        "base_model": str(args.base_model.name),
        "trigger_word": char_id,
        "comfy_deploy_path": str(args.deploy_dir / f"{output_name}.safetensors"),
    }
    state_file.write_text(json.dumps(state_data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Asset Resolver] Updated state manifest: {state_file}")

    print("\nAll done! The LoRA is ready to be used by Workflow Builder & ComfyUI API.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
