import os
import urllib.request
import sys

MODELS_DIR = r"benchmarks/models"
os.makedirs(MODELS_DIR, exist_ok=True)

url = "https://github.com/ultralytics/assets/releases/download/v8.3.0/sam2.1_b.pt"
dest = os.path.join(MODELS_DIR, "sam2.1_b.pt")

if os.path.exists(dest) and os.path.getsize(dest) > 50 * 1024 * 1024:
    print(f"Already exists: {dest} ({os.path.getsize(dest)} bytes)")
else:
    print(f"Downloading from {url} to {dest}...")
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req) as resp, open(dest, 'wb') as out_f:
        total = int(resp.headers.get('content-length', 0))
        readsofar = 0
        blocksize = 1024 * 1024
        while True:
            chunk = resp.read(blocksize)
            if not chunk:
                break
            out_f.write(chunk)
            readsofar += len(chunk)
            if total > 0:
                percent = readsofar * 100.0 / total
                sys.stdout.write(f"\r{readsofar // (1024*1024)}MB / {total // (1024*1024)}MB ({percent:.1f}%)")
                sys.stdout.flush()
    print(f"\nDownload complete! Size: {os.path.getsize(dest)} bytes")
