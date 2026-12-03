#!/usr/bin/env python3
"""
1080p 2D explainer video renderer (v10)
- Clean canvas without unwanted grids, frames, or progress bars
- Automatic chroma-key (green/blue screen) removal for cutout sprites
- Composes atomic cutout sprites with kinetic motion & programmatic cloning
- Renders live programmatic time/number widgets & sand particles
- Selective character appearance with damped spring entrance + idle float + grounded drop shadow
- Requires explicit --audio <file> OR --skip-audio; SFX deferred
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen, Request
from PIL import Image, ImageFont

from props_renderer import (
    animate_sprite_layer,
    remove_chroma_key,
    render_character_layer,
    render_programmatic_widget,
)


def load_font(root_dir: Path, size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = [
        root_dir / "fonts" / ("NotoSansArabic-Bold.ttf" if bold else "DejaVuSans-Bold.ttf"),
        root_dir / "fonts" / "DejaVuSans-Bold.ttf",
        Path("/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def fetch_image(url: str, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    ext = Path(url.split("?")[0]).suffix or ".png"
    target = cache_dir / f"{digest}{ext}"
    if target.exists():
        return target
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=30) as resp:
        target.write_bytes(resp.read())
    return target


def load_scaled_rgba(
    source: str,
    cache_dir: Path,
    max_w: int,
    max_h: int,
    cover: bool = False,
    chroma_key: str = "none",
) -> Image.Image | None:
    try:
        src_path = Path(source)
        local_path = src_path if src_path.exists() else fetch_image(source, cache_dir)
        img = Image.open(local_path).convert("RGBA")
        if chroma_key and chroma_key.lower() not in ("none", "false", "no"):
            img = remove_chroma_key(img, key_mode=chroma_key)
        if cover:
            ratio = max(max_w / max(1, img.width), max_h / max(1, img.height))
            new_size = (max(1, int(img.width * ratio)), max(1, int(img.height * ratio)))
            resized = img.resize(new_size, Image.Resampling.LANCZOS)
            left = max(0, (resized.width - max_w) // 2)
            top = max(0, (resized.height - max_h) // 2)
            return resized.crop((left, top, left + max_w, top + max_h))
        ratio = min(max_w / max(1, img.width), max_h / max(1, img.height))
        new_size = (max(1, int(img.width * ratio)), max(1, int(img.height * ratio)))
        return img.resize(new_size, Image.Resampling.LANCZOS)
    except Exception as exc:
        print(f"Warning: could not load image '{source}': {exc}")
        return None


def detect_pose_from_text(text: str, assets_data: dict) -> str:
    if not text:
        return ""
    lowered = text.lower()
    poses = assets_data.get("character_poses", {})
    best_key = ""
    best_score = 0
    for key, info in poses.items():
        score = 0
        for tag in info.get("tags", []):
            if tag.lower() in lowered:
                score += 2
        if key.replace("_", " ") in lowered:
            score += 3
        if score > best_score:
            best_score = score
            best_key = key
    return best_key if best_score > 0 else ""


def render_chunk_frames(
    scene: dict,
    assets_data: dict,
    root_dir: Path,
    frames_dir: Path,
    cache_dir: Path,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
) -> list[Path]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    duration = float(scene.get("duration", 3.5))
    total_frames = max(1, int(round(duration * fps)))

    bg_color = tuple(scene.get("bg_color", [11, 15, 23]))
    accent_color = tuple(scene.get("accent_color", [56, 189, 248]))

    bg_source = scene.get("background_path") or scene.get("background_url") or ""
    bg_img = load_scaled_rgba(bg_source, cache_dir, width, height, cover=True, chroma_key="none") if bg_source else None

    explicit_pose = scene.get("pose", "")
    cue_text = scene.get("cue_text") or scene.get("transcript") or scene.get("caption") or ""
    pose_key = explicit_pose.strip() if explicit_pose.strip() else detect_pose_from_text(cue_text, assets_data)
    anchor_x = int(scene.get("anchor_x", int(width * 0.80)))

    pose_img = None
    if pose_key:
        pose_entry = assets_data.get("character_poses", {}).get(pose_key, {})
        if pose_entry.get("url"):
            pose_img = load_scaled_rgba(pose_entry["url"], cache_dir, int(width * 0.34), int(height * 0.78), chroma_key="none")

    loaded_layers = []
    for layer in scene.get("layers", []):
        src = layer.get("path") or layer.get("url") or ""
        if not src:
            continue
        max_w = int(layer.get("max_w", 340))
        max_h = int(layer.get("max_h", 340))
        chroma_mode = layer.get("chroma_key", "auto")
        img = load_scaled_rgba(src, cache_dir, max_w, max_h, chroma_key=chroma_mode)
        if img is not None:
            loaded_layers.append((img, layer))

    single_media = scene.get("media_path") or scene.get("media_url") or ""
    if single_media and not loaded_layers:
        img = load_scaled_rgba(single_media, cache_dir, 820, 560, chroma_key=scene.get("chroma_key", "auto"))
        if img is not None:
            loaded_layers.append((img, {"motion": "pop", "start_pos": [int(width * 0.42), int(height * 0.5)]}))

    widgets = scene.get("widgets", [])
    if scene.get("widget"):
        widgets = [scene["widget"]] + widgets

    font_large = load_font(root_dir, size=54, bold=True)
    font_small = load_font(root_dir, size=34, bold=True)

    written = []
    for idx in range(total_frames):
        t_sec = idx / max(1, fps)
        frame = Image.new("RGBA", (width, height), (*bg_color, 255))

        if bg_img is not None:
            frame.alpha_composite(bg_img, (0, 0))

        for spr_img, l_cfg in loaded_layers:
            animate_sprite_layer(frame, spr_img, l_cfg, t_sec, duration)

        for w_cfg in widgets:
            render_programmatic_widget(frame, w_cfg, accent_color, font_large, font_small, t_sec, duration)

        if pose_img is not None:
            render_character_layer(
                canvas=frame,
                pose_img=pose_img,
                anchor_x=anchor_x,
                bottom_y=height,
                t_sec=t_sec,
                fps=fps,
            )

        out_frame = frames_dir / f"frame_{idx:05d}.png"
        frame.convert("RGB").save(out_frame, "PNG")
        written.append(out_frame)
    return written


def encode_chunk_mp4(frames_dir: Path, output_mp4: Path, fps: int = 30) -> None:
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-framerate",
        str(fps),
        "-i",
        str(frames_dir / "frame_%05d.png"),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "20",
        str(output_mp4),
    ]
    subprocess.run(cmd, check=True)


def concat_segments(segment_paths: list[Path], merged_mp4: Path, work_dir: Path) -> None:
    concat_list = work_dir / "concat_list.txt"
    with open(concat_list, "w", encoding="utf-8") as f:
        for seg in segment_paths:
            f.write(f"file '{seg.resolve()}'\n")
    merged_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-c",
        "copy",
        str(merged_mp4),
    ]
    subprocess.run(cmd, check=True)


def mux_audio_if_present(video_path: Path, audio_path: Path | None, final_output: Path) -> None:
    final_output.parent.mkdir(parents=True, exist_ok=True)
    if audio_path and audio_path.exists():
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-shortest",
            str(final_output),
        ]
        subprocess.run(cmd, check=True)
    else:
        if video_path.resolve() != final_output.resolve():
            shutil.copy2(video_path, final_output)


def main() -> None:
    parser = argparse.ArgumentParser(description="1080p 2D explainer video renderer v10")
    parser.add_argument("--storyboard", required=True, help="Path to storyboard JSON")
    parser.add_argument("--library", default="library/assets_library.json")
    parser.add_argument("--audio", default="", help="Path to voiceover or music audio file (Step 1)")
    parser.add_argument("--skip-audio", action="store_true", help="Explicitly confirm user skipped Step 1 audio")
    parser.add_argument("--output", default="workspace/output_1080p.mp4")
    parser.add_argument("--fps", type=int, default=30)
    args = parser.parse_args()

    if not args.audio.strip() and not args.skip_audio:
        sys.exit(
            "BLOCKED [Audio Step Required]: Ask the user for an audio/music track first, "
            "then pass either --audio <path> or --skip-audio."
        )

    root_dir = Path(__file__).resolve().parent.parent
    storyboard = json.loads(Path(args.storyboard).read_text(encoding="utf-8"))
    assets_data = json.loads(Path(args.library).read_text(encoding="utf-8"))
    scenes = storyboard.get("scenes", [])

    work_dir = Path("workspace/render_work")
    cache_dir = Path("workspace/asset_cache")
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    segment_files = []
    for idx, scene in enumerate(scenes):
        seg_frames_dir = work_dir / f"seg_{idx:03d}_frames"
        seg_mp4 = work_dir / f"seg_{idx:03d}.mp4"
        render_chunk_frames(
            scene=scene,
            assets_data=assets_data,
            root_dir=root_dir,
            frames_dir=seg_frames_dir,
            cache_dir=cache_dir,
            width=1920,
            height=1080,
            fps=args.fps,
        )
        encode_chunk_mp4(seg_frames_dir, seg_mp4, args.fps)
        segment_files.append(seg_mp4)
        shutil.rmtree(seg_frames_dir, ignore_errors=True)

    if segment_files:
        raw_merged = work_dir / "merged_video.mp4"
        concat_segments(segment_files, raw_merged, work_dir)
        audio_file = Path(args.audio) if args.audio.strip() else None
        mux_audio_if_present(raw_merged, audio_file, Path(args.output))
        print(f"Rendered final video: {args.output}")


if __name__ == "__main__":
    main()
