#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont


WIDTH = 1920
HEIGHT = 1080

BG = (11, 18, 32)
CARD_BG = (19, 28, 49)
CARD_BORDER = (36, 50, 78)
EMERALD_BG = (14, 41, 35)
EMERALD_BORDER = (16, 185, 129)
TEXT_PRIMARY = (248, 250, 252)
TEXT_BODY = (226, 232, 240)
TEXT_MUTED = (148, 163, 184)
ACCENT_RED = (239, 68, 68)
ACCENT_BLUE = (59, 130, 246)
ACCENT_AMBER = (245, 158, 11)
ACCENT_GREEN = (16, 185, 129)
PHONE_BEZEL = (30, 41, 59)


def find_fonts(start_dir):
    candidates = []
    for base in [start_dir, *start_dir.parents, Path.cwd(), *Path.cwd().parents]:
        for rel in [
            "app/assets/fonts/pretendard",
            "assets/fonts/pretendard",
            "fonts/pretendard",
        ]:
            folder = base / rel
            if folder.is_dir():
                candidates.append(folder)

    for folder in candidates:
        reg = folder / "Pretendard-Regular.ttf"
        med = folder / "Pretendard-Medium.ttf"
        bold = folder / "Pretendard-Bold.ttf"
        if reg.is_file() and bold.is_file():
            return {
                "regular": str(reg),
                "medium": str(med if med.is_file() else reg),
                "bold": str(bold),
                "index": 0,
            }

    ttc = Path("/System/Library/Fonts/AppleSDGothicNeo.ttc")
    if ttc.is_file():
        return {"regular": str(ttc), "medium": str(ttc), "bold": str(ttc), "index": 0, "bold_index": 6}

    fallback = Path("/System/Library/Fonts/Supplemental/AppleGothic.ttf")
    if fallback.is_file():
        return {"regular": str(fallback), "medium": str(fallback), "bold": str(fallback), "index": 0}

    raise RuntimeError("한국어 폰트를 찾을 수 없습니다. Pretendard 또는 AppleSDGothicNeo 폰트가 필요합니다.")


def load_font(fonts, weight, size):
    path = fonts.get(weight, fonts["regular"])
    index = fonts.get("bold_index", 0) if weight == "bold" and "bold_index" in fonts else fonts.get("index", 0)
    try:
        return ImageFont.truetype(path, size=size, index=index)
    except OSError:
        return ImageFont.truetype(path, size=size)


def wrap_text(draw, text, font, max_width):
    lines = []
    for raw_para in (text or "").splitlines() or [""]:
        if not raw_para.strip():
            lines.append("")
            continue
        current = ""
        for ch in raw_para:
            candidate = current + ch
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
            else:
                if current:
                    lines.append(current.rstrip())
                    current = ch.lstrip()
                else:
                    lines.append(ch)
                    current = ""
        if current:
            lines.append(current.rstrip())
    return lines


def draw_wrapped(draw, xy, text, font, fill, max_width, line_gap=8, max_lines=None):
    x, y = xy
    lines = wrap_text(draw, text, font, max_width)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        if lines[-1]:
            lines[-1] = lines[-1][:-1] + "…"
    bbox = font.getbbox("가Ag")
    line_height = (bbox[3] - bbox[1]) + line_gap
    for index, line in enumerate(lines):
        draw.text((x, y + index * line_height), line, font=font, fill=fill)
    return y + len(lines) * line_height


def measure_wrapped_height(draw, text, font, max_width, line_gap=8):
    lines = wrap_text(draw, text, font, max_width)
    bbox = font.getbbox("가Ag")
    line_height = (bbox[3] - bbox[1]) + line_gap
    return len(lines) * line_height


def draw_pill(draw, xy, text, font, bg_color, fg_color, pad_x=18, pad_y=8):
    x, y = xy
    tw = draw.textlength(text, font=font)
    bbox = font.getbbox("가Ag")
    th = bbox[3] - bbox[1]
    w = int(tw + pad_x * 2)
    h = int(th + pad_y * 2)
    draw.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=bg_color)
    draw.text((x + pad_x, y + pad_y - 2), text, font=font, fill=fg_color)
    return w, h


def resolve_image(base_dir, path_str):
    p = Path(path_str)
    if p.is_absolute() and p.is_file():
        return p
    rel = (base_dir / p).resolve()
    if rel.is_file():
        return rel
    raise RuntimeError(f"슬라이드 스크린샷을 찾을 수 없습니다: {path_str}")


def render_phone_with_boxes(canvas, base_dir, shot_path, boxes, frame_rect, fonts):
    fx, fy, fw, fh = frame_rect
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([fx, fy, fx + fw, fy + fh], radius=44, fill=PHONE_BEZEL, outline=(51, 65, 85), width=3)

    pad = 14
    inner_x, inner_y = fx + pad, fy + pad
    inner_w, inner_h = fw - pad * 2, fh - pad * 2

    img = Image.open(resolve_image(base_dir, shot_path)).convert("RGBA")
    orig_w, orig_h = img.size
    scale = min(inner_w / orig_w, inner_h / orig_h)
    disp_w, disp_h = int(orig_w * scale), int(orig_h * scale)
    paste_x = inner_x + (inner_w - disp_w) // 2
    paste_y = inner_y + (inner_h - disp_h) // 2

    resized = img.resize((disp_w, disp_h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (disp_w, disp_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, disp_w, disp_h], radius=32, fill=255)
    canvas.paste(resized, (paste_x, paste_y), mask)

    if boxes:
        overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        badge_font = load_font(fonts, "bold", 20)
        for idx, box in enumerate(boxes, start=1):
            bx, by, bw, bh = box
            rx1 = paste_x + int(bx * scale)
            ry1 = paste_y + int(by * scale)
            rx2 = paste_x + int((bx + bw) * scale)
            ry2 = paste_y + int((by + bh) * scale)
            odraw.rounded_rectangle([rx1, ry1, rx2, ry2], radius=12, fill=(239, 68, 68, 42), outline=(239, 68, 68, 255), width=5)
            badge_r = 16
            cx = max(paste_x + badge_r, rx1 - 6)
            cy = max(paste_y + badge_r, ry1 - 6)
            odraw.ellipse([cx - badge_r, cy - badge_r, cx + badge_r, cy + badge_r], fill=(239, 68, 68, 255))
            label = str(idx)
            lw = odraw.textlength(label, font=badge_font)
            odraw.text((cx - lw / 2, cy - 12), label, font=badge_font, fill=(255, 255, 255, 255))
        canvas.alpha_composite(overlay)


def draw_footer(draw, slide_num, total_slides, fonts):
    f = load_font(fonts, "medium", 20)
    draw.text((64, HEIGHT - 46), "검증맨 · 검증 브리핑 (빈 컨텍스트 UI/UX 리뷰)", font=f, fill=TEXT_MUTED)
    counter = f"{slide_num} / {total_slides}"
    cw = draw.textlength(counter, font=f)
    draw.text((WIDTH - 64 - cw, HEIGHT - 46), counter, font=f, fill=TEXT_MUTED)


def render_title_slide(slide, slide_num, total_slides, fonts):
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (*BG, 255))
    draw = ImageDraw.Draw(canvas)
    pill_font = load_font(fonts, "bold", 22)
    title_font = load_font(fonts, "bold", 58)
    sub_font = load_font(fonts, "regular", 28)
    card_title_font = load_font(fonts, "bold", 28)
    card_body_font = load_font(fonts, "regular", 23)

    draw_pill(draw, (80, 76), slide.get("badge", "검증 브리핑"), pill_font, (30, 58, 138), (147, 197, 253))
    y = draw_wrapped(draw, (80, 146), slide.get("title", "검증 브리핑"), title_font, TEXT_PRIMARY, WIDTH - 160, line_gap=12)
    y = draw_wrapped(draw, (80, y + 18), slide.get("subtitle", ""), sub_font, TEXT_MUTED, WIDTH - 160, line_gap=10)

    items = slide.get("top_issues", [])[:3]
    card_top = max(y + 54, 380)
    card_w = (WIDTH - 160 - 48) // max(1, len(items))
    card_h = 540
    for idx, item in enumerate(items):
        cx = 80 + idx * (card_w + 24)
        draw.rounded_rectangle([cx, card_top, cx + card_w, card_top + card_h], radius=24, fill=CARD_BG, outline=CARD_BORDER, width=2)
        draw_pill(draw, (cx + 28, card_top + 28), f"핵심 문제 {idx + 1}", pill_font, (127, 29, 29), (254, 202, 202))
        iy = draw_wrapped(draw, (cx + 28, card_top + 96), item.get("title", ""), card_title_font, TEXT_PRIMARY, card_w - 56, line_gap=8)
        draw_wrapped(draw, (cx + 28, iy + 20), item.get("detail", ""), card_body_font, TEXT_BODY, card_w - 56, line_gap=10)

    draw_footer(draw, slide_num, total_slides, fonts)
    return canvas.convert("RGB")


def render_screen_slide(slide, base_dir, slide_num, total_slides, fonts):
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (*BG, 255))
    draw = ImageDraw.Draw(canvas)

    render_phone_with_boxes(
        canvas,
        base_dir,
        slide["screenshot"],
        slide.get("boxes", []),
        (64, 56, 480, 936),
        fonts,
    )
    draw = ImageDraw.Draw(canvas)

    rx = 592
    rw = WIDTH - rx - 64
    pill_font = load_font(fonts, "bold", 21)
    head_font = load_font(fonts, "bold", 38)
    label_font = load_font(fonts, "bold", 21)
    body_font = load_font(fonts, "regular", 22)

    pw, _ = draw_pill(draw, (rx, 56), slide.get("screen_label", "화면 점검"), pill_font, (127, 29, 29), (254, 202, 202))
    if slide.get("category"):
        draw_pill(draw, (rx + pw + 14, 56), slide["category"], pill_font, (30, 58, 138), (191, 219, 254))

    y = draw_wrapped(draw, (rx, 118), slide.get("headline", ""), head_font, TEXT_PRIMARY, rw, line_gap=10, max_lines=2)
    y += 22

    blocks = [
        ("적발된 문제", slide.get("problem", ""), ACCENT_RED, CARD_BG, CARD_BORDER),
        ("현업 표준 키워드 · 원리", slide.get("keywords", ""), ACCENT_BLUE, CARD_BG, CARD_BORDER),
        ("레퍼런스 사례", slide.get("reference", ""), ACCENT_AMBER, CARD_BG, CARD_BORDER),
        ("다음에 바로 쓸 한 줄 지시어", slide.get("prompt", ""), ACCENT_GREEN, EMERALD_BG, EMERALD_BORDER),
    ]

    for title, text, accent, bg, border in blocks:
        if not text:
            continue
        inner_w = rw - 52
        th = measure_wrapped_height(draw, text, body_font, inner_w, line_gap=7)
        box_h = max(92, 48 + th + 20)
        if y + box_h > HEIGHT - 68:
            box_h = max(78, HEIGHT - 68 - y)
        draw.rounded_rectangle([rx, y, rx + rw, y + box_h], radius=18, fill=bg, outline=border, width=2)
        draw.rounded_rectangle([rx, y + 12, rx + 7, y + box_h - 12], radius=3, fill=accent)
        draw.text((rx + 26, y + 16), title, font=label_font, fill=accent)
        draw_wrapped(draw, (rx + 26, y + 48), text, body_font, TEXT_BODY, inner_w, line_gap=7)
        y += box_h + 16

    draw_footer(draw, slide_num, total_slides, fonts)
    return canvas.convert("RGB")


def render_map_slide(slide, base_dir, slide_num, total_slides, fonts):
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (*BG, 255))
    draw = ImageDraw.Draw(canvas)
    pill_font = load_font(fonts, "bold", 22)
    head_font = load_font(fonts, "bold", 42)
    cap_font = load_font(fonts, "bold", 22)
    body_font = load_font(fonts, "regular", 23)

    draw_pill(draw, (64, 56), slide.get("badge", "화면 맵 전체 점검"), pill_font, (30, 58, 138), (191, 219, 254))
    y = draw_wrapped(draw, (64, 114), slide.get("headline", "화면 맵 흐름 점검"), head_font, TEXT_PRIMARY, WIDTH - 128, line_gap=8)

    screens = slide.get("screens", [])[:4]
    n = max(1, len(screens))
    total_w = WIDTH - 128
    gap = 42
    frame_w = min(280, (total_w - gap * (n - 1)) // n)
    frame_h = 540
    start_x = (WIDTH - (frame_w * n + gap * (n - 1))) // 2
    top_y = y + 26

    for idx, item in enumerate(screens):
        fx = start_x + idx * (frame_w + gap)
        cap = item.get("label", "")
        cw = draw.textlength(cap, font=cap_font)
        draw.text((fx + (frame_w - cw) / 2, top_y), cap, font=cap_font, fill=TEXT_PRIMARY)
        render_phone_with_boxes(canvas, base_dir, item["screenshot"], item.get("boxes", []), (fx, top_y + 36, frame_w, frame_h), fonts)
        draw = ImageDraw.Draw(canvas)
        if idx < n - 1:
            arrow_x = fx + frame_w + gap // 2
            arrow_y = top_y + 36 + frame_h // 2
            draw.text((arrow_x - 10, arrow_y - 16), "→", font=load_font(fonts, "bold", 32), fill=ACCENT_AMBER)

    notes_y = top_y + 36 + frame_h + 26
    notes = slide.get("findings", [])[:3]
    draw.rounded_rectangle([64, notes_y, WIDTH - 64, HEIGHT - 64], radius=20, fill=CARD_BG, outline=CARD_BORDER, width=2)
    ny = notes_y + 22
    for note in notes:
        ny = draw_wrapped(draw, (92, ny), f"• {note}", body_font, TEXT_BODY, WIDTH - 184, line_gap=6)
        ny += 10

    draw_footer(draw, slide_num, total_slides, fonts)
    return canvas.convert("RGB")


def render_keywords_slide(slide, slide_num, total_slides, fonts):
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (*BG, 255))
    draw = ImageDraw.Draw(canvas)
    pill_font = load_font(fonts, "bold", 22)
    head_font = load_font(fonts, "bold", 44)
    kw_font = load_font(fonts, "bold", 30)
    src_font = load_font(fonts, "medium", 22)
    body_font = load_font(fonts, "regular", 24)

    draw_pill(draw, (64, 56), "오늘 챙길 UX 키워드", pill_font, (6, 78, 59), (167, 243, 208))
    y = draw_wrapped(draw, (64, 118), slide.get("headline", "오늘 챙길 키워드 3개"), head_font, TEXT_PRIMARY, WIDTH - 128)

    items = slide.get("items", [])[:3]
    card_y = y + 40
    card_w = (WIDTH - 128 - 48) // max(1, len(items))
    card_h = HEIGHT - card_y - 84
    for idx, item in enumerate(items):
        cx = 64 + idx * (card_w + 24)
        draw.rounded_rectangle([cx, card_y, cx + card_w, card_y + card_h], radius=24, fill=CARD_BG, outline=CARD_BORDER, width=2)
        draw_pill(draw, (cx + 28, card_y + 28), f"KEYWORD {idx + 1}", pill_font, (30, 58, 138), (191, 219, 254))
        ky = draw_wrapped(draw, (cx + 28, card_y + 92), item.get("term", ""), kw_font, TEXT_PRIMARY, card_w - 56, line_gap=8)
        sy = draw_wrapped(draw, (cx + 28, ky + 12), f"출처: {item.get('source', '')}", src_font, ACCENT_AMBER, card_w - 56, line_gap=6)
        draw_wrapped(draw, (cx + 28, sy + 24), item.get("summary", ""), body_font, TEXT_BODY, card_w - 56, line_gap=10)

    draw_footer(draw, slide_num, total_slides, fonts)
    return canvas.convert("RGB")


def render_tokens_slide(slide, slide_num, total_slides, fonts):
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (*BG, 255))
    draw = ImageDraw.Draw(canvas)
    pill_font = load_font(fonts, "bold", 22)
    head_font = load_font(fonts, "bold", 40)
    title_font = load_font(fonts, "bold", 25)
    body_font = load_font(fonts, "regular", 22)

    draw_pill(draw, (64, 52), "토큰 모니터링 & 자동화 후보", pill_font, (120, 53, 15), (253, 230, 138))
    y = draw_wrapped(draw, (64, 110), slide.get("headline", "이번 사이클 토큰 소모 및 스크립트화 후보"), head_font, TEXT_PRIMARY, WIDTH - 128)

    stages = slide.get("stages", [])[:2]
    top_y = y + 24
    half_w = (WIDTH - 128 - 24) // 2
    stage_h = 186
    for idx, st in enumerate(stages):
        sx = 64 + idx * (half_w + 24)
        draw.rounded_rectangle([sx, top_y, sx + half_w, top_y + stage_h], radius=20, fill=CARD_BG, outline=CARD_BORDER, width=2)
        draw.text((sx + 26, top_y + 20), st.get("name", ""), font=title_font, fill=ACCENT_BLUE)
        draw_wrapped(draw, (sx + 26, top_y + 60), st.get("usage", ""), body_font, TEXT_PRIMARY, half_w - 52, line_gap=7)
        draw_wrapped(draw, (sx + 26, top_y + 120), st.get("reason", ""), body_font, TEXT_MUTED, half_w - 52, line_gap=6)

    why_y = top_y + stage_h + 20
    why_h = 152
    draw.rounded_rectangle([64, why_y, WIDTH - 64, why_y + why_h], radius=20, fill=CARD_BG, outline=CARD_BORDER, width=2)
    draw.text((90, why_y + 18), "왜 토큰이 들었는가 & 줄이는 방법", font=title_font, fill=ACCENT_AMBER)
    draw_wrapped(draw, (90, why_y + 56), slide.get("analysis", ""), body_font, TEXT_BODY, WIDTH - 180, line_gap=7)

    scripts = slide.get("script_candidates", [])[:3]
    sc_y = why_y + why_h + 22
    sc_w = (WIDTH - 128 - 48) // max(1, len(scripts))
    sc_h = HEIGHT - sc_y - 72
    for idx, cand in enumerate(scripts):
        cx = 64 + idx * (sc_w + 24)
        draw.rounded_rectangle([cx, sc_y, cx + sc_w, sc_y + sc_h], radius=20, fill=EMERALD_BG, outline=EMERALD_BORDER, width=2)
        draw_pill(draw, (cx + 24, sc_y + 20), f"스크립트 후보 {idx + 1}", pill_font, (6, 95, 70), (209, 250, 229))
        cy = draw_wrapped(draw, (cx + 24, sc_y + 76), cand.get("title", ""), title_font, TEXT_PRIMARY, sc_w - 48, line_gap=7)
        draw_wrapped(draw, (cx + 24, cy + 14), cand.get("effect", ""), body_font, TEXT_BODY, sc_w - 48, line_gap=8)

    draw_footer(draw, slide_num, total_slides, fonts)
    return canvas.convert("RGB")


def probe_duration(path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return float(res.stdout.strip())


def build_video(spec_path, keep_frames=False):
    spec_path = spec_path.resolve()
    base_dir = spec_path.parent
    data = json.loads(spec_path.read_text(encoding="utf-8"))
    slides = data.get("slides", [])
    if not slides:
        raise RuntimeError("briefing.json에 slides가 없습니다.")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("ffmpeg와 ffprobe가 필요합니다.")

    fonts = find_fonts(base_dir)
    has_say = bool(shutil.which("say"))
    voice = data.get("voice", "Yuna")
    rate = str(data.get("rate", 215))
    out_mp4 = (base_dir / data.get("output", "briefing.mp4")).resolve()

    frames_dir = base_dir / "frames"
    if keep_frames:
        frames_dir.mkdir(exist_ok=True)

    total = len(slides)
    with TemporaryDirectory(prefix="geomjeung-video-") as tmp:
        workdir = Path(tmp)
        segment_paths = []
        for idx, slide in enumerate(slides, start=1):
            kind = slide.get("type", "screen")
            if kind == "title":
                frame = render_title_slide(slide, idx, total, fonts)
            elif kind == "screen":
                frame = render_screen_slide(slide, base_dir, idx, total, fonts)
            elif kind == "map":
                frame = render_map_slide(slide, base_dir, idx, total, fonts)
            elif kind == "keywords":
                frame = render_keywords_slide(slide, idx, total, fonts)
            elif kind == "tokens":
                frame = render_tokens_slide(slide, idx, total, fonts)
            else:
                raise RuntimeError(f"지원하지 않는 슬라이드 유형입니다: {kind}")

            frame_path = (frames_dir if keep_frames else workdir) / f"slide-{idx:02}.png"
            frame.save(frame_path)

            narration = (slide.get("narration") or "").strip()
            seg_mp4 = workdir / f"seg-{idx:02}.mp4"
            if has_say and narration:
                aiff_path = workdir / f"seg-{idx:02}.aiff"
                subprocess.run(["say", "-v", voice, "-r", rate, "-o", str(aiff_path), narration], check=True)
                duration = max(4.5, probe_duration(aiff_path) + 0.65)
                cmd = [
                    "ffmpeg", "-y", "-v", "error",
                    "-loop", "1", "-i", str(frame_path),
                    "-i", str(aiff_path),
                    "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "30",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    "-t", f"{duration:.2f}",
                    str(seg_mp4),
                ]
            else:
                duration = float(slide.get("duration", 5.5))
                cmd = [
                    "ffmpeg", "-y", "-v", "error",
                    "-loop", "1", "-i", str(frame_path),
                    "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "30",
                    "-c:a", "aac", "-b:a", "128k",
                    "-t", f"{duration:.2f}",
                    str(seg_mp4),
                ]
            subprocess.run(cmd, check=True)
            segment_paths.append(seg_mp4)

        concat_list = workdir / "concat.txt"
        concat_list.write_text("\n".join(f"file '{p}'" for p in segment_paths) + "\n", encoding="utf-8")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", "-movflags", "+faststart", str(out_mp4)],
            check=True,
        )
    return out_mp4


def main():
    parser = argparse.ArgumentParser(description="briefing.json으로 검증 브리핑 영상(briefing.mp4)을 생성합니다.")
    parser.add_argument("briefing_json", type=Path, help="briefing.json 경로")
    parser.add_argument("--keep-frames", action="store_true", help="렌더링된 슬라이드 PNG를 frames/에 남깁니다.")
    args = parser.parse_args()
    try:
        out_mp4 = build_video(args.briefing_json, keep_frames=args.keep_frames)
        print(out_mp4)
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
