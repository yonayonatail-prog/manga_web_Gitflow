"""Real-mode post-processing. Pillow is the only builder dependency."""
from PIL import Image, ImageChops, ImageFilter, ImageStat, ImageOps


def style_lines(raw_file, extracted_file, width):
    source = Image.open(raw_file).convert('RGB')
    lines = Image.open(extracted_file).convert('L').resize(source.size, Image.Resampling.LANCZOS)
    if ImageStat.Stat(lines).mean[0] < 127:
        lines = ImageOps.invert(lines)
    original_lines = lines.copy()
    strength = min(5, abs(width - 1) * 2)
    radius = int(strength)
    if strength:
        operation = ImageFilter.MinFilter if width > 1 else ImageFilter.MaxFilter
        base = lines.filter(operation(radius * 2 + 1)) if radius else lines
        next_level = lines.filter(operation((radius + 1) * 2 + 1))
        lines = Image.blend(base, next_level, strength - radius)
    # Retain filled foreground pixels; extracted lines are an intermediate style
    # representation, not the delivered transparent outline-only character.
    monochrome = ImageOps.grayscale(source).convert('RGB')
    if width < 1:
        monochrome = ImageChops.add(monochrome, ImageChops.subtract(lines, original_lines).convert('RGB'))
    result = ImageChops.multiply(monochrome, lines.convert('RGB'))
    result.save(extracted_file)


def finish_cut(image_file, mask_file, invert=False, feather=0):
    image = Image.open(image_file).convert('RGBA')
    alpha = Image.open(mask_file).convert('L').resize(image.size, Image.Resampling.LANCZOS) if mask_file else image.getchannel('A')
    if invert:
        alpha = ImageOps.invert(alpha)
    if feather:
        alpha = alpha.filter(ImageFilter.GaussianBlur(feather))
    extrema = alpha.getextrema()
    if extrema[1] < 16:
        raise ValueError('SAM mask is empty. target / threshold を調整してください')
    if extrema[0] > 240:
        raise ValueError('SAM mask covers the entire image. target / threshold を調整してください')
    image.putalpha(alpha)
    image.save(image_file)
    if mask_file:
        alpha.save(mask_file)
