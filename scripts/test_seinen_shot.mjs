import http from 'http';

async function main() {
  const promptPayload = {
    prompt: {
      '1': {
        inputs: { ckpt_name: 'animagine-xl-4.0-opt.safetensors' },
        class_type: 'CheckpointLoaderSimple'
      },
      '8': {
        inputs: {
          model: ['1', 0],
          clip: ['1', 1],
          lora_name: 'mio_sdxl_v1.safetensors',
          strength_model: 1.3,
          strength_clip: 1.0
        },
        class_type: 'LoraLoader'
      },
      '2': {
        inputs: {
          clip: ['8', 1],
          text: 'mio, 1boy, natural short dark hair, bangs, glasses, casual spring jacket over t-shirt, open shirt, black undershirt, long pants, expressive eyes, full body shot, walking with hands in pockets, glaring down at an empty aluminum can, calm serious expression, realistic proportions, accurate anatomy, seinen manga anatomy, slender build, fine lineart, delicate lineart, thin lines, clean manga ink lineart, monochrome, screentone, white background, masterpiece, best quality, no text, no balloons, no panel borders'
        },
        class_type: 'CLIPTextEncode'
      },
      '3': {
        inputs: {
          clip: ['8', 1],
          text: 'chibi, deformed, sd, cartoon, caricature, stylized anatomy, oversized head, big head, gag manga style, comedic exaggeration, funny face, goofy expression, bold lines, thick lines, heavy lines, thick outlines, marker pen, colored, green clothes, chromatic, colorful, center part, parted bangs, exposed forehead, thick frame glasses, round glasses, anime eyes, big eyes, sparkling eyes, shoujo manga, bishounen, 3d, realistic, photorealistic, heavy shadows, hatching, worst quality, low quality, normal quality, text, speech balloons, watermark, extra people, blurry, panel borders'
        },
        class_type: 'CLIPTextEncode'
      },
      '4': {
        inputs: { width: 768, height: 1024, batch_size: 1 },
        class_type: 'EmptyLatentImage'
      },
      '5': {
        inputs: {
          seed: 81100,
          steps: 25,
          cfg: 5.5,
          sampler_name: 'euler_ancestral',
          scheduler: 'normal',
          denoise: 1,
          model: ['8', 0],
          positive: ['2', 0],
          negative: ['3', 0],
          latent_image: ['4', 0]
        },
        class_type: 'KSampler'
      },
      '6': {
        inputs: { samples: ['5', 0], vae: ['1', 2] },
        class_type: 'VAEDecode'
      },
      '7': {
        inputs: { filename_prefix: 'MangaGitflow/p001_01_seinen_test', images: ['6', 0] },
        class_type: 'SaveImage'
      }
    }
  };

  const payload = JSON.stringify(promptPayload);
  const postReq = http.request('http://127.0.0.1:8188/prompt', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': Buffer.byteLength(payload)
    }
  }, (res) => {
    let b = '';
    res.on('data', c => b += c);
    res.on('end', () => console.log('ComfyUI Response:', b));
  });
  postReq.write(payload);
  postReq.end();
}

main().catch(console.error);
