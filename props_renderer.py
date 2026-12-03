#!/usr/bin/env python3
"""
Programmatic animation engine for 1080p 2D explainer scenes:
- Damped spring pop-up entrance + subtle idle float + grounded shadow for character poses
- Automatic chroma-key (green/blue screen) background removal for cutout sprites
- Multi-sprite motion layers (walk/step, swim, swoop, crawl, pop)
- Programmatic sprite spawning/replication (e.g., 1 egg image -> animated clutch/grid of 100 eggs)
- Programmatic animated timers, clocks, calendars, counters, and sand particles
"""
import math
from PIL import Image, ImageDraw, ImageFilter, ImageFont


def spring_progress(t_sec: float, damping: float = 14.0, stiffness: float = 170.0, mass: float = 0.8) -> float:
    if t_sec <= 0.0:
        return 0.0
    w0 = math.sqrt(stiffness / mass)
    zeta = damping / (2.0 * math.sqrt(stiffness * mass))
    if zeta < 1.0:
        wd = w0 * math.sqrt(1.0 - zeta * zeta)
        envelope = math.exp(-zeta * w0 * t_sec)
        return 1.0 - envelope * (math.cos(wd * t_sec) + (zeta * w0 / wd) * math.sin(wd * t_sec))
    envelope = math.exp(-w0 * t_sec)
    return 1.0 - envelope * (1.0 + w0 * t_sec)


def remove_chroma_key(
    img: Image.Image,
    key_mode: str = "auto",
    tolerance: float = 68.0,
    softness: float = 28.0,
) -> Image.Image:
    """
    Removes solid green-screen (#00FF00 / dominant green) or blue-screen backgrounds
    from cutout sprites while preserving semi-transparent anti-aliased edges.
    If the image already has real transparency (alpha < 250 on border/interior),
    it keeps existing transparency cleanly.
    """
    rgba = img.convert("RGBA")
    pixels = list(rgba.getdata())
    if not pixels:
        return rgba

    has_existing_alpha = any(p[3] < 250 for p in pixels[:: max(1, len(pixels) // 4000)])
    if has_existing_alpha:
        return rgba

    mode = (key_mode or "auto").lower()
    if mode == "auto":
        # Sample border pixels to detect green vs blue chroma key
        w, h = rgba.size
        border = []
        for x in range(w):
            border.append(rgba.getpixel((x, 0)))
            border.append(rgba.getpixel((x, h - 1)))
        for y in range(h):
            border.append(rgba.getpixel((0, y)))
            border.append(rgba.getpixel((w - 1, y)))
        green_votes = sum(1 for r, g, b, _ in border if g - max(r, b) > 25)
        blue_votes = sum(1 for r, g, b, _ in border if b - max(r, g) > 25)
        mode = "green" if green_votes >= blue_votes else "blue"

    out_pixels = []
    for r, g, b, a in pixels:
        if mode == "green":
            # Green dominance & distance to pure green (0, 255, 0)
            dom = g - max(r, b)
            dist = math.sqrt((r - 0) ** 2 + (g - 255) ** 2 + (b - 0) ** 2)
        else:
            dom = b - max(r, g)
            dist = math.sqrt((r - 0) ** 2 + (g - 0) ** 2 + (b - 255) ** 2)

        metric = min(dist, max(0.0, 120.0 - dom * 1.4))
        if metric <= tolerance:
            out_pixels.append((r, g, b, 0))
        elif metric < tolerance + softness:
            factor = (metric - tolerance) / softness
            new_a = int(round(a * max(0.0, min(1.0, factor))))
            # Spill suppression on edge pixels
            if mode == "green" and g > max(r, b):
                g = max(r, b)
            elif mode == "blue" and b > max(r, g):
                b = max(r, g)
            out_pixels.append((r, g, b, new_a))
        else:
            if mode == "green" and g - max(r, b) > 15:
                g = min(g, int(max(r, b) + 12))
            elif mode == "blue" and b - max(r, g) > 15:
                b = min(b, int(max(r, g) + 12))
            out_pixels.append((r, g, b, a))

    cleaned = Image.new("RGBA", rgba.size)
    cleaned.putdata(out_pixels)
    return cleaned


def render_character_layer(
    canvas: Image.Image,
    pose_img: Image.Image,
    anchor_x: int,
    bottom_y: int,
    t_sec: float,
    fps: int = 30,
) -> tuple[int, int, int, int]:
    s = spring_progress(t_sec, damping=14.0, stiffness=170.0, mass=0.8)
    enter_dy = (1.0 - s) * 44.0
    scale = 0.92 + (1.0 - 0.92) * s
    rotate_deg = -1.8 * (1.0 - s)

    frame_num = t_sec * fps
    idle_float = math.sin(frame_num / 14.0) * 4.0

    new_w = max(1, int(round(pose_img.width * scale)))
    new_h = max(1, int(round(pose_img.height * scale)))
    transformed = pose_img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    if abs(rotate_deg) > 0.03:
        transformed = transformed.rotate(
            rotate_deg,
            resample=Image.Resampling.BICUBIC,
            expand=True,
        )

    px = int(round(anchor_x - transformed.width / 2.0))
    py = int(round(bottom_y - transformed.height + 8 + enter_dy + idle_float))

    alpha = transformed.getchannel("A")
    shadow = Image.new("RGBA", transformed.size, (0, 0, 0, 155))
    shadow.putalpha(alpha.point(lambda a: int(a * 0.55)))
    shadow_blurred = shadow.filter(ImageFilter.GaussianBlur(radius=14))

    canvas.alpha_composite(shadow_blurred, (px, py + 16))
    canvas.alpha_composite(transformed, (px, py))
    return (px, py, px + transformed.width, py + transformed.height)


def animate_sprite_layer(
    canvas: Image.Image,
    sprite_img: Image.Image,
    layer_cfg: dict,
    t_sec: float,
    duration: float,
) -> None:
    motion = layer_cfg.get("motion", "pop")
    start_pos = layer_cfg.get("start_pos", [640, 540])
    end_pos = layer_cfg.get("end_pos", start_pos)
    spawn_count = max(1, int(layer_cfg.get("spawn_count", 1)))
    layout = layer_cfg.get("layout", "swarm")
    highlight_count = int(layer_cfg.get("highlight_count", 0))
    cols = max(1, int(layer_cfg.get("cols", 10)))
    spacing = layer_cfg.get("spacing", [54, 54])

    for i in range(spawn_count):
        stagger_delay = (i / max(1, spawn_count)) * min(0.55, duration * 0.45)
        local_t = t_sec - stagger_delay
        if local_t < 0.0:
            continue

        s = spring_progress(local_t, damping=13.0, stiffness=180.0, mass=0.75)
        local_prog = max(0.0, min(1.0, local_t / max(0.05, duration - stagger_delay)))

        if spawn_count == 1:
            bx = start_pos[0] + (end_pos[0] - start_pos[0]) * local_prog
            by = start_pos[1] + (end_pos[1] - start_pos[1]) * local_prog
        elif layout == "grid":
            r = i // cols
            c = i % cols
            bx = start_pos[0] + c * spacing[0]
            by = start_pos[1] + r * spacing[1]
        else:
            ox = ((i * 73) % 260) - 130
            oy = ((i * 47) % 160) - 80
            bx = (start_pos[0] + ox) + (end_pos[0] - start_pos[0]) * local_prog
            by = (start_pos[1] + oy) + (end_pos[1] - start_pos[1]) * local_prog

        rot = 0.0
        scale = min(1.12, max(0.05, s))

        if motion == "walk_step":
            step_phase = t_sec * 7.5 + i
            by -= abs(math.sin(step_phase)) * 12.0
            rot = math.sin(step_phase) * 5.5
        elif motion == "swim":
            by += math.sin(t_sec * 3.4 + i) * 14.0
            rot = math.cos(t_sec * 3.4 + i) * 4.0
        elif motion == "swoop":
            arc = math.sin(local_prog * math.pi) * 140.0
            by -= arc
            rot = -18.0 * math.cos(local_prog * math.pi)
        elif motion == "crawl":
            wiggle = math.sin(t_sec * 10.0 + i * 1.7)
            by += wiggle * 5.0
            rot = wiggle * 6.0

        w = max(1, int(round(sprite_img.width * scale)))
        h = max(1, int(round(sprite_img.height * scale)))
        spr = sprite_img.resize((w, h), Image.Resampling.LANCZOS)

        if highlight_count > 0 and i >= highlight_count:
            r_ch, g_ch, b_ch, a_ch = spr.split()
            spr = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch.point(lambda a: int(a * 0.26))))

        if abs(rot) > 0.05:
            spr = spr.rotate(rot, resample=Image.Resampling.BICUBIC, expand=True)

        px = int(round(bx - spr.width / 2.0))
        py = int(round(by - spr.height / 2.0))
        canvas.alpha_composite(spr, (px, py))


def render_programmatic_widget(
    canvas: Image.Image,
    widget: dict,
    accent_color: tuple[int, int, int],
    font_large: ImageFont.FreeTypeFont,
    font_small: ImageFont.FreeTypeFont,
    t_sec: float,
    duration: float,
) -> None:
    if not widget:
        return
    w_type = widget.get("type", "").lower()
    cx, cy = widget.get("pos", [480, 260])
    label = widget.get("label", "")
    prog = max(0.0, min(1.0, t_sec / max(0.05, duration)))
    s = spring_progress(t_sec, damping=14.0, stiffness=170.0, mass=0.8)
    if s <= 0.02:
        return

    draw = ImageDraw.Draw(canvas, "RGBA")

    if w_type in ("clock", "timer", "stopwatch", "ساعة", "مؤقت"):
        radius = int(76 * min(1.0, s))
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(15, 23, 42, 230), outline=(*accent_color, 255), width=7)
        min_angle = -math.pi / 2 + prog * math.pi * 8.0
        hour_angle = -math.pi / 2 + prog * math.pi * 1.5
        draw.line([(cx, cy), (cx + math.cos(hour_angle) * radius * 0.5, cy + math.sin(hour_angle) * radius * 0.5)], fill=(248, 250, 252, 255), width=7)
        draw.line([(cx, cy), (cx + math.cos(min_angle) * radius * 0.78, cy + math.sin(min_angle) * radius * 0.78)], fill=(*accent_color, 255), width=5)
        draw.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill=(248, 250, 252, 255))

    elif w_type in ("calendar", "months", "days", "تقويم", "أشهر"):
        start_val = int(widget.get("from", 1))
        end_val = int(widget.get("to", 60))
        unit = widget.get("unit", "")
        cur_val = int(round(start_val + (end_val - start_val) * prog))
        box_w, box_h = 190, 175
        x1, y1 = cx - box_w // 2, cy - box_h // 2
        draw.rounded_rectangle([x1, y1, x1 + box_w, y1 + box_h], radius=22, fill=(24, 31, 46, 240), outline=(*accent_color, 255), width=5)
        draw.rounded_rectangle([x1 + 3, y1 + 3, x1 + box_w - 3, y1 + 46], radius=18, fill=(*accent_color, 255))
        num_str = f"{cur_val} {unit}".strip()
        nb = draw.textbbox((0, 0), num_str, font=font_large)
        draw.text((cx - (nb[2] - nb[0]) // 2, y1 + 68), num_str, fill=(248, 250, 252, 255), font=font_large)

    elif w_type in ("counter", "stat", "ratio", "عداد", "رقم"):
        start_val = float(widget.get("from", 0))
        end_val = float(widget.get("to", 100))
        prefix = widget.get("prefix", "")
        suffix = widget.get("suffix", "")
        cur = start_val + (end_val - start_val) * prog
        val_str = f"{prefix}{int(round(cur))}{suffix}"
        nb = draw.textbbox((0, 0), val_str, font=font_large)
        draw.text((cx - (nb[2] - nb[0]) // 2 + 2, cy - 30 + 3), val_str, fill=(0, 0, 0, 190), font=font_large)
        draw.text((cx - (nb[2] - nb[0]) // 2, cy - 30), val_str, fill=(*accent_color, 255), font=font_large)

    elif w_type in ("sand_particles", "dig_particles", "رمل"):
        for p in range(18):
            phase = (t_sec * 3.2 + p * 0.17) % 1.0
            ang = -math.pi * (0.2 + 0.6 * ((p * 37) % 10) / 10.0)
            dist = phase * 135.0
            px = cx + math.cos(ang) * dist
            py = cy + math.sin(ang) * dist + (phase * phase * 95.0)
            r = 5 if p % 2 == 0 else 3
            draw.ellipse([px - r, py - r, px + r, py + r], fill=(234, 179, 8, int(255 * (1.0 - phase))))

    if label:
        lb = draw.textbbox((0, 0), label, font=font_small)
        lx = cx - (lb[2] - lb[0]) // 2
        ly = cy + 98
        draw.text((lx + 2, ly + 2), label, fill=(0, 0, 0, 190), font=font_small)
        draw.text((lx, ly), label, fill=(248, 250, 252, 255), font=font_small)
