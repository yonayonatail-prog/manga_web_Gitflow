"""Optional ComfyUI source-pack nodes. No additional Python dependencies."""
import json
import re
from pathlib import Path
import torch
import torch.nn.functional as F
from PIL import Image, ImageFilter, ImageChops
import numpy as np
import folder_paths


class MangaPackPanel:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'master_json': ('STRING', {'multiline': True}), 'panel_id': ('STRING', {'default': 'p001_01'})}}
    RETURN_TYPES = ('STRING', 'STRING', 'INT', 'FLOAT', 'STRING')
    RETURN_NAMES = ('panel_json', 'visual_prompt', 'seed', 'line_width', 'segment_target')
    FUNCTION = 'extract'
    CATEGORY = 'Manga Gitflow/Source'

    def extract(self, master_json, panel_id):
        master = json.loads(master_json)
        panel = next(p for page in master['pages'] for p in page['panels'] if p['id'] == panel_id)
        visual = panel['visual']
        char = next(c for c in master['characters'] if c['id'] == visual['character'])
        prompt = ', '.join([char['prompt'], visual['shot'], visual['pose'], visual['expression'], visual['prompt'], master['style']['visual']])
        return (json.dumps(panel, ensure_ascii=False), prompt, visual['seed'], panel['line']['width'], panel['segment']['target'])


class MangaLineComposite:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'image': ('IMAGE',), 'lines': ('IMAGE',), 'width': ('FLOAT', {'default': 1.0, 'min': .2, 'max': 4, 'step': .1})}}
    RETURN_TYPES = ('IMAGE',)
    FUNCTION = 'composite'
    CATEGORY = 'Manga Gitflow/Line'

    def composite(self, image, lines, width):
        result = []
        for i, source in enumerate(image):
            raw = Image.fromarray(np.clip(source[..., :3].cpu().numpy() * 255, 0, 255).astype(np.uint8)).convert('L')
            line = Image.fromarray(np.clip(lines[min(i, len(lines) - 1), ..., :3].cpu().numpy() * 255, 0, 255).astype(np.uint8)).convert('L').resize(raw.size)
            if np.asarray(line).mean() < 127:
                line = Image.fromarray(255 - np.asarray(line))
            original_line = line.copy()
            strength = min(5, abs(width - 1) * 2)
            radius = int(strength)
            if strength:
                operation = ImageFilter.MinFilter if width > 1 else ImageFilter.MaxFilter
                base = line.filter(operation(radius * 2 + 1)) if radius else line
                line = Image.blend(base, line.filter(operation((radius + 1) * 2 + 1)), strength - radius)
            if width < 1:
                raw = ImageChops.add(raw, ImageChops.subtract(line, original_line))
            merged = ImageChops.multiply(raw, line).convert('RGB')
            result.append(torch.from_numpy(np.asarray(merged).copy()).float() / 255)
        return (torch.stack(result),)


class MangaForegroundRGBA:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'image': ('IMAGE',), 'foreground_mask': ('MASK',), 'invert': ('BOOLEAN', {'default': False}), 'feather': ('FLOAT', {'default': 1, 'min': 0, 'max': 20})}}
    RETURN_TYPES = ('IMAGE', 'MASK')
    RETURN_NAMES = ('rgba', 'foreground_mask')
    FUNCTION = 'cut'
    CATEGORY = 'Manga Gitflow/Segment'

    def cut(self, image, foreground_mask, invert, feather):
        mask = foreground_mask.to(image.device)
        if mask.ndim == 2:
            mask = mask.unsqueeze(0)
        if mask.ndim != 3 or mask.shape[0] not in [1, image.shape[0]]:
            raise ValueError('Expected [H,W] or [B,H,W] foreground MASK')
        mask = F.interpolate(mask.unsqueeze(1), image.shape[1:3], mode='bilinear', align_corners=False).squeeze(1)
        if mask.shape[0] == 1:
            mask = mask.expand(image.shape[0], -1, -1)
        if invert:
            mask = 1 - mask
        if feather:
            softened = []
            for item in mask:
                pil = Image.fromarray(np.clip(item.cpu().numpy() * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(feather))
                softened.append(torch.from_numpy(np.asarray(pil).copy()).to(image.device).float() / 255)
            mask = torch.stack(softened)
        mask = mask.clamp(0, 1)
        return (torch.cat([image[..., :3], mask.unsqueeze(-1)], dim=-1), mask)


class MangaSaveCut:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'rgba': ('IMAGE',), 'foreground_mask': ('MASK',), 'panel_json': ('STRING', {'multiline': True}), 'source_revision': ('STRING', {'default': 'uncommitted'}), 'filename_prefix': ('STRING', {'default': 'MangaGitflow/cut'})}}
    RETURN_TYPES = ()
    FUNCTION = 'save'
    OUTPUT_NODE = True
    CATEGORY = 'Manga Gitflow/Output'

    def save(self, rgba, foreground_mask, panel_json, source_revision, filename_prefix):
        panel = json.loads(panel_json)
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', panel['id']):
            raise ValueError('Invalid panel id')
        if rgba.shape[-1] != 4:
            raise ValueError('Connect MangaForegroundRGBA (filled RGBA), not extracted lines')
        folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(filename_prefix, folder_paths.get_output_directory(), rgba.shape[2], rgba.shape[1])
        if foreground_mask.ndim == 2:
            foreground_mask = foreground_mask.unsqueeze(0)
        outputs = []
        for i, item in enumerate(rgba):
            stem = f'{filename}_{counter + i:05}_'
            image = Image.fromarray(np.clip(item.cpu().numpy() * 255, 0, 255).astype(np.uint8))
            image.save(Path(folder) / (stem + '.png'))
            mask = image.getchannel('A')
            mask.save(Path(folder) / (stem + '_mask.png'))
            metadata = {'panel_id': panel['id'], 'source_revision': source_revision, 'seed': panel['visual']['seed'], 'source': 'generated', 'locked': False, 'file': stem + '.png', 'mask': stem + '_mask.png', 'panel': panel}
            (Path(folder) / (stem + '.json')).write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
            outputs.append({'filename': stem + '.png', 'subfolder': subfolder, 'type': 'output'})
        return {'ui': {'images': outputs}}


NODE_CLASS_MAPPINGS = {cls.__name__: cls for cls in [MangaPackPanel, MangaLineComposite, MangaForegroundRGBA, MangaSaveCut]}
NODE_DISPLAY_NAME_MAPPINGS = {'MangaPackPanel': 'Master Pack → Panel', 'MangaLineComposite': 'Filled Manga + Line Weight', 'MangaForegroundRGBA': 'Foreground Mask → RGBA', 'MangaSaveCut': 'Save Cut + Mask + JSON'}
