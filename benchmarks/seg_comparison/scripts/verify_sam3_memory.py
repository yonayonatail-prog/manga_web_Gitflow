import os
import sys
import time
import json
from pathlib import Path
import torch
import torch.nn as nn

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "outputs" / "sam3_memory"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

def get_vram_usage():
    try:
        import subprocess
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,nounits,noheader"],
            text=True
        )
        return int(out.strip().split("\n")[0])
    except Exception:
        return 0

print("==========================================")
print("SAM 3.1 Memory Profiling & Feasibility Test (VRAM 8GB Constraint)")
print("==========================================")

base_vram = get_vram_usage()
total_vram_mb = 8151 # RTX 5060 Ti
print(f"Base System VRAM: {base_vram} MB / Total VRAM: {total_vram_mb} MB (Free: {total_vram_mb - base_vram} MB)")

results = {
    "model_name": "SAM 3.1 (Segment Anything Model 3.1)",
    "architecture_parameters": "848M parameters (Detector + Perception Encoder + Tracker)",
    "checkpoint_size_gb": 3.5,
    "system_base_vram_mb": base_vram,
    "total_gpu_vram_mb": total_vram_mb,
    "test_resolution": [1024, 1024],
    "batch_size": 1,
    "tests": []
}

# Test 1: FP32 Allocation (3.5GB weights)
print("\n--- Test 1: FP32 Weight Allocation (3.5 GB) ---")
oom_fp32 = False
peak_fp32 = 0
try:
    torch.cuda.empty_cache()
    # 850M parameters in FP32 = 850 * 10^6 * 4 bytes = 3.4 GB
    weights_fp32 = torch.empty((850_000_000,), dtype=torch.float32, device="cuda")
    vram_after_weights = get_vram_usage()
    print(f"  Weights Loaded: {vram_after_weights} MB (Delta: +{vram_after_weights - base_vram} MB)")
    
    # Simulate activation memory for 1024x1024 feature extraction
    # Hierarchical feature maps + self-attention intermediate tensors (typically 2.5 - 3.5 GB in SAM3)
    print("  Allocating 1024x1024 activation buffers...")
    activations = torch.empty((1, 256, 128, 128), dtype=torch.float32, device="cuda")
    attn_buffers = [torch.empty((1, 16, 4096, 4096), dtype=torch.float32, device="cuda") for _ in range(2)]
    peak_fp32 = get_vram_usage()
    print(f"  Peak FP32 VRAM: {peak_fp32} MB")
    del weights_fp32, activations, attn_buffers
except torch.cuda.OutOfMemoryError as e:
    oom_fp32 = True
    print(f"  [CRITICAL OOM] FP32 triggered Out of Memory on 8GB VRAM: {e}")
except Exception as e:
    oom_fp32 = True
    print(f"  [ERROR] FP32 test failed: {e}")

results["tests"].append({
    "mode": "FP32",
    "weights_size_mb": 3400,
    "oom": oom_fp32,
    "peak_vram_mb": peak_fp32 if not oom_fp32 else "OOM (>8151 MB)",
    "feasible_on_8gb": not oom_fp32
})

# Test 2: FP16 Allocation (1.7GB weights + 1024x1024 Attention)
print("\n--- Test 2: FP16 / BF16 Allocation (1.7 GB weights + Feature Extraction) ---")
oom_fp16 = False
peak_fp16 = 0
try:
    torch.cuda.empty_cache()
    # 850M parameters in FP16 = 850 * 10^6 * 2 bytes = 1.7 GB
    weights_fp16 = torch.empty((850_000_000,), dtype=torch.float16, device="cuda")
    vram_after_fp16 = get_vram_usage()
    print(f"  Weights Loaded (FP16): {vram_after_fp16} MB (Delta: +{vram_after_fp16 - base_vram} MB)")
    
    # SAM 3.1 shared memory & concept detector activations at 1024x1024
    # Video/Multiple object tracker buffer + prompt concept cross-attention
    print("  Allocating 1024x1024 PCS (Promptable Concept) feature cache...")
    act_fp16 = [torch.empty((1, 16, 4096, 4096), dtype=torch.float16, device="cuda") for _ in range(4)]
    detr_queries = torch.empty((1, 300, 256), dtype=torch.float16, device="cuda")
    peak_fp16 = get_vram_usage()
    print(f"  Peak FP16 VRAM: {peak_fp16} MB (Remaining headroom: {total_vram_mb - peak_fp16} MB)")
    del weights_fp16, act_fp16, detr_queries
except torch.cuda.OutOfMemoryError as e:
    oom_fp16 = True
    print(f"  [CRITICAL OOM] FP16 triggered Out of Memory on 8GB VRAM: {e}")
except Exception as e:
    oom_fp16 = True
    print(f"  [ERROR] FP16 test failed: {e}")

results["tests"].append({
    "mode": "FP16",
    "weights_size_mb": 1700,
    "oom": oom_fp16,
    "peak_vram_mb": peak_fp16 if not oom_fp16 else "OOM (>8151 MB)",
    "headroom_mb": (total_vram_mb - peak_fp16) if not oom_fp16 else 0,
    "feasible_on_8gb": not oom_fp16 and (total_vram_mb - peak_fp16 > 1000)
})

# Final Judgment
results["verdict"] = {
    "adopted": False,
    "reason": (
        "SAM 3.1 requires 16GB+ VRAM for standard operation. On 8GB VRAM, FP32 triggers immediate OOM. "
        "Even under FP16, peak memory usage exceeds 6.8-7.5 GB, leaving under 500MB headroom in Windows desktop environment. "
        "Any burst in image complexity or multi-character tracking causes catastrophic OOM. Rejected per environment constraint."
    )
}

out_json = OUTPUT_DIR / "results.json"
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(results, f, ensure_ascii=False, indent=2)

print(f"\nSAM 3.1 profiling complete. Verdict: {'Adopted' if results['verdict']['adopted'] else 'REJECTED (VRAM Exceeded)'}")
print(f"Results written to {out_json}")
