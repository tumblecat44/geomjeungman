#!/usr/bin/env python3
import argparse
import html
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import urllib.request

from preview import screenshot_size


GSAP_URL = "https://cdn.jsdelivr.net/npm/gsap@3/dist/gsap.min.js"


def find_edge_tts():
    found = shutil.which("edge-tts")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "edge-tts"
    return str(local) if local.is_file() else None


def find_hyperframes_cmd():
    cache_root = Path("/private/tmp/.npm-cache/_npx")
    if cache_root.is_dir():
        for candidate in cache_root.glob("*/node_modules/hyperframes/bin/hyperframes.mjs"):
            if candidate.is_file() and shutil.which("node"):
                return [shutil.which("node"), str(candidate)]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--yes", "hyperframes"]
    raise RuntimeError("hyperframes 실행을 위해 Node.js / npx가 필요합니다.")


def ensure_gsap(dest_path):
    cache_file = Path.home() / ".cache" / "geomjeungman" / "gsap.min.js"
    if not cache_file.is_file():
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(GSAP_URL, cache_file)
    shutil.copyfile(cache_file, dest_path)


def copy_fonts(start_dir, fonts_dir):
    fonts_dir.mkdir(parents=True, exist_ok=True)
    for base in [start_dir, *start_dir.parents, Path.cwd(), *Path.cwd().parents]:
        for rel in ["app/assets/fonts/pretendard", "assets/fonts/pretendard", "fonts/pretendard"]:
            folder = base / rel
            if folder.is_dir() and (folder / "Pretendard-Regular.ttf").is_file():
                mapping = {}
                for weight, filename in [
                    ("400", "Pretendard-Regular.ttf"),
                    ("500", "Pretendard-Medium.ttf"),
                    ("600", "Pretendard-SemiBold.ttf"),
                    ("700", "Pretendard-Bold.ttf"),
                ]:
                    src = folder / filename
                    if src.is_file():
                        shutil.copyfile(src, fonts_dir / filename)
                        mapping[weight] = f"fonts/{filename}"
                return mapping
    return {}


def probe_duration(path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return float(res.stdout.strip())


def resolve_image(base_dir, path_str):
    p = Path(path_str)
    if p.is_absolute() and p.is_file():
        return p
    rel = (base_dir / p).resolve()
    if rel.is_file():
        return rel
    raise RuntimeError(f"슬라이드 스크린샷을 찾을 수 없습니다: {path_str}")


def synthesize_audio(slides, workdir, voice, rate):
    edge_tts = find_edge_tts()
    has_say = bool(shutil.which("say"))
    audio_segments = []
    timeline = []
    cursor = 0.0
    pad_sec = 0.7

    for idx, slide in enumerate(slides, start=1):
        narration = (slide.get("narration") or "").strip()
        raw_audio = None
        if narration and edge_tts:
            mp3_path = workdir / f"voice-{idx:02}.mp3"
            for candidate_voice in dict.fromkeys([voice, "ko-KR-SunHiNeural", "ko-KR-InJoonNeural"]):
                for _attempt in range(2):
                    try:
                        mp3_path.unlink(missing_ok=True)
                        subprocess.run(
                            [edge_tts, "--voice", candidate_voice, f"--rate={rate}", "--text", narration, "--write-media", str(mp3_path)],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=25,
                            check=True,
                        )
                        if mp3_path.is_file() and mp3_path.stat().st_size > 1000:
                            raw_audio = mp3_path
                            voice = candidate_voice
                            break
                    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                        mp3_path.unlink(missing_ok=True)
                if raw_audio is not None:
                    break

        if raw_audio is None and narration and has_say:
            aiff_path = workdir / f"voice-{idx:02}.aiff"
            subprocess.run(["say", "-v", "Yuna", "-r", "210", "-o", str(aiff_path), narration], check=True)
            raw_audio = aiff_path

        seg_wav = workdir / f"seg-{idx:02}.wav"
        if raw_audio is not None:
            speech_dur = probe_duration(raw_audio)
            slot_dur = round(max(4.5, speech_dur + pad_sec), 2)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", str(raw_audio),
                    "-af", f"apad=whole_dur={slot_dur:.2f}",
                    "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
                    str(seg_wav),
                ],
                check=True,
            )
        else:
            slot_dur = round(float(slide.get("duration", 5.5)), 2)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-t", f"{slot_dur:.2f}",
                    "-c:a", "pcm_s16le",
                    str(seg_wav),
                ],
                check=True,
            )

        audio_segments.append(seg_wav)
        timeline.append((round(cursor, 2), slot_dur))
        cursor = round(cursor + slot_dur, 2)

    concat_txt = workdir / "audio_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in audio_segments) + "\n", encoding="utf-8")
    narration_mp3 = workdir / "narration.mp3"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-c:a", "libmp3lame", "-b:a", "192k",
            str(narration_mp3),
        ],
        check=True,
    )
    return narration_mp3, timeline, round(cursor, 2)


def esc(text):
    return html.escape(text or "").replace("\n", "<br>")


def clean_label(text):
    return (text or "").replace(" · ", "  /  ").replace("·", "/")


def shorten_sentence(text, limit=135):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",. ")
    return cut + "…"


def render_phone_html(img_rel, dims, boxes, mask_id):
    orig_w, orig_h = dims
    stroke = max(5, round(orig_w * 0.0055))
    radius = max(18, round(orig_w * 0.02))
    tag_size = max(44, round(orig_w * 0.042))
    font_size = max(24, round(tag_size * 0.56))

    holes = []
    outlines = []
    for idx, box in enumerate(boxes or [], start=1):
        bx, by, bw, bh = box
        holes.append(
            f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="{radius}" fill="black" />'
        )
        tx = max(0, bx - 4)
        ty = max(0, by - tag_size + 6)
        outlines.append(
            f'<g class="spot-ring" data-box-idx="{idx}">'
            f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="{radius}" '
            f'fill="none" stroke="#D9383A" stroke-width="{stroke}" />'
            f'<rect x="{tx}" y="{ty}" width="{tag_size}" height="{tag_size}" rx="8" fill="#D9383A" />'
            f'<text x="{tx + tag_size / 2}" y="{ty + tag_size * 0.7}" text-anchor="middle" '
            f'fill="#FFFFFF" font-size="{font_size}" font-weight="700" font-family="Pretendard, sans-serif">{idx:02}</text>'
            f'</g>'
        )

    dim_layer = ""
    if boxes:
        dim_layer = (
            f'<defs><mask id="{mask_id}">'
            f'<rect x="0" y="0" width="{orig_w}" height="{orig_h}" fill="white" />'
            f'{"".join(holes)}'
            f'</mask></defs>'
            f'<rect x="0" y="0" width="{orig_w}" height="{orig_h}" fill="rgba(20,20,20,0.44)" mask="url(#{mask_id})" />'
        )

    return (
        f'<div class="phone-shell">'
        f'  <div class="phone-screen">'
        f'    <img src="{html.escape(img_rel)}" alt="" />'
        f'    <svg class="spot-svg" viewBox="0 0 {orig_w} {orig_h}" preserveAspectRatio="none">'
        f'      {dim_layer}{"".join(outlines)}'
        f'    </svg>'
        f'  </div>'
        f'</div>'
    )


def build_slide_html(idx, total, slide, start_sec, dur_sec, base_dir, assets_dir):
    kind = slide.get("type", "screen")
    scene_id = f"scene-{idx:02}"

    if kind == "title":
        issues = slide.get("top_issues", [])[:3]
        cols = []
        for i, item in enumerate(issues, start=1):
            cols.append(
                f'<div class="ed-col anim-item">'
                f'  <div class="col-num">{i:02}</div>'
                f'  <div class="col-title">{esc(clean_label(item.get("title", "")))}</div>'
                f'  <div class="col-body">{esc(shorten_sentence(item.get("detail", ""), 95))}</div>'
                f'</div>'
            )
        body = (
            f'<div class="title-wrap">'
            f'  <div class="meta-bar anim-item"><span>{esc(clean_label(slide.get("badge", "검증 브리핑")))}</span><span>16:9 EDITORIAL BRIEFING</span></div>'
            f'  <h1 class="hero-title anim-item">{esc(slide.get("title", ""))}</h1>'
            f'  <p class="hero-sub anim-item">{esc(clean_label(slide.get("subtitle", "")))}</p>'
            f'  <div class="hairline anim-item"></div>'
            f'  <div class="three-cols">{"".join(cols)}</div>'
            f'</div>'
        )

    elif kind == "screen":
        src = resolve_image(base_dir, slide["screenshot"])
        copied = assets_dir / f"shot-{idx:02}-{src.name}"
        shutil.copyfile(src, copied)
        dims = screenshot_size(src) or [1206, 2622]
        phone_html = render_phone_html(f"assets/{copied.name}", dims, slide.get("boxes", []), f"mask-{idx:02}")

        kw_raw = clean_label(slide.get("keywords", ""))
        kw_main = kw_raw.split("|")[0].strip()
        summary_text = slide.get("takeaway") or shorten_sentence(slide.get("problem", ""), 125)
        ref_text = shorten_sentence(clean_label(slide.get("reference", "")), 105)
        caption_text = shorten_sentence(slide.get("narration", ""), 88)

        body = (
            f'<div class="split-layout">'
            f'  <div class="left-stage anim-phone">{phone_html}</div>'
            f'  <div class="right-editorial">'
            f'    <div class="meta-bar anim-item">'
            f'      <span class="meta-index">{idx:02} / {total:02}</span>'
            f'      <span class="meta-label">{esc(clean_label(slide.get("screen_label", "")))}</span>'
            f'      <span class="meta-cat">{esc(clean_label(slide.get("category", "")))}</span>'
            f'    </div>'
            f'    <h2 class="screen-headline anim-item">{esc(slide.get("headline", ""))}</h2>'
            f'    <div class="keyword-block anim-item">'
            f'      <div class="kicker">STANDARD UX KEYWORD</div>'
            f'      <div class="keyword-title">{esc(kw_main)}</div>'
            f'    </div>'
            f'    <div class="diag-block anim-item">'
            f'      <div class="kicker">핵심 진단</div>'
            f'      <div class="diag-text">{esc(summary_text)}</div>'
            f'    </div>'
            f'    <div class="ref-block anim-item">'
            f'      <div class="kicker">레퍼런스 기준</div>'
            f'      <div class="ref-text">{esc(ref_text)}</div>'
            f'    </div>'
            f'    <div class="caption-strip anim-item">{esc(caption_text)}</div>'
            f'  </div>'
            f'</div>'
        )

    elif kind == "map":
        screens = slide.get("screens", [])[:4]
        thumbs = []
        for s_idx, item in enumerate(screens):
            src = resolve_image(base_dir, item["screenshot"])
            copied = assets_dir / f"map-{idx:02}-{s_idx:02}-{src.name}"
            shutil.copyfile(src, copied)
            dims = screenshot_size(src) or [1206, 2622]
            phone_html = render_phone_html(f"assets/{copied.name}", dims, item.get("boxes", []), f"mask-map-{idx:02}-{s_idx:02}")
            thumbs.append(
                f'<div class="map-item anim-item">'
                f'  <div class="map-cap">{esc(item.get("label", ""))}</div>'
                f'  {phone_html}'
                f'</div>'
            )
            if s_idx < len(screens) - 1:
                thumbs.append('<div class="map-arrow anim-item">→</div>')

        findings_html = "".join(
            f'<div class="map-finding"><strong>{f_idx:02}</strong><span>{esc(shorten_sentence(clean_label(note), 115))}</span></div>'
            for f_idx, note in enumerate(slide.get("findings", [])[:3], start=1)
        )
        body = (
            f'<div class="map-wrap">'
            f'  <div class="meta-bar anim-item"><span>{idx:02} / {total:02}</span><span>{esc(clean_label(slide.get("badge", "화면 맵 전체 점검")))}</span></div>'
            f'  <h2 class="map-headline anim-item">{esc(slide.get("headline", ""))}</h2>'
            f'  <div class="map-row">{"".join(thumbs)}</div>'
            f'  <div class="map-findings anim-item">{findings_html}</div>'
            f'</div>'
        )

    elif kind == "keywords":
        cols = []
        for k_idx, item in enumerate(slide.get("items", [])[:3], start=1):
            cols.append(
                f'<div class="ed-col anim-item">'
                f'  <div class="col-num">{k_idx:02}</div>'
                f'  <div class="kw-term">{esc(clean_label(item.get("term", "")))}</div>'
                f'  <div class="kw-src">{esc(clean_label(item.get("source", "")))}</div>'
                f'  <div class="col-body">{esc(clean_label(item.get("summary", "")))}</div>'
                f'</div>'
            )
        body = (
            f'<div class="title-wrap">'
            f'  <div class="meta-bar anim-item"><span>{idx:02} / {total:02}</span><span>TODAY UX VOCABULARY</span></div>'
            f'  <h2 class="hero-title compact anim-item">{esc(slide.get("headline", "오늘 챙길 키워드 3개"))}</h2>'
            f'  <div class="hairline anim-item"></div>'
            f'  <div class="three-cols">{"".join(cols)}</div>'
            f'</div>'
        )

    elif kind == "tokens":
        stages = slide.get("stages", [])[:2]
        stage_cols = "".join(
            f'<div class="token-stat">'
            f'  <div class="kicker">{esc(clean_label(st.get("name", "")))}</div>'
            f'  <div class="token-val">{esc(clean_label(st.get("usage", "")))}</div>'
            f'  <div class="token-reason">{esc(clean_label(st.get("reason", "")))}</div>'
            f'</div>'
            for st in stages
        )
        cands = "".join(
            f'<div class="ed-col anim-item">'
            f'  <div class="col-num">0{c_idx}</div>'
            f'  <div class="col-title">{esc(clean_label(cand.get("title", "")))}</div>'
            f'  <div class="col-body">{esc(clean_label(cand.get("effect", "")))}</div>'
            f'</div>'
            for c_idx, cand in enumerate(slide.get("script_candidates", [])[:3], start=1)
        )
        body = (
            f'<div class="tokens-wrap">'
            f'  <div class="meta-bar anim-item"><span>{idx:02} / {total:02}</span><span>TOKEN AUDIT & AUTOMATION</span></div>'
            f'  <h2 class="hero-title compact anim-item">{esc(slide.get("headline", "토큰 소모 & 스크립트화 후보"))}</h2>'
            f'  <div class="token-grid anim-item">{stage_cols}</div>'
            f'  <div class="token-why anim-item"><span class="kicker">소모 원인 & 절감 전략</span><p>{esc(shorten_sentence(clean_label(slide.get("analysis", "")), 165))}</p></div>'
            f'  <div class="hairline anim-item"></div>'
            f'  <div class="three-cols">{cands}</div>'
            f'</div>'
        )
    else:
        raise RuntimeError(f"지원하지 않는 슬라이드 유형입니다: {kind}")

    return (
        f'<section id="{scene_id}" class="clip scene" data-start="{start_sec:.2f}" '
        f'data-duration="{dur_sec:.2f}" data-track-index="0" data-kind="{kind}">'
        f'  {body}'
        f'  <div class="footer">'
        f'    <span>검증맨  /  빈 컨텍스트 검증 브리핑</span>'
        f'    <span>전체 지시어와 원문은 briefing.md 참고</span>'
        f'  </div>'
        f'</section>'
    )


def build_html_document(slides, timeline, total_dur, font_map, base_dir, assets_dir):
    font_faces = "\n".join(
        f"@font-face {{ font-family: 'Pretendard'; font-weight: {w}; src: url('{p}') format('truetype'); }}"
        for w, p in font_map.items()
    )
    total = len(slides)
    sections_html = "\n".join(
        build_slide_html(idx, total, slide, timeline[idx - 1][0], timeline[idx - 1][1], base_dir, assets_dir)
        for idx, slide in enumerate(slides, start=1)
    )

    timeline_js = "\n".join(
        f"""
        (function() {{
          var s = document.getElementById('scene-{idx:02}');
          var t = {timeline[idx - 1][0]:.2f};
          var d = {timeline[idx - 1][1]:.2f};
          tl.set(s, {{ opacity: 1 }}, t);
          var phone = s.querySelector('.anim-phone');
          if (phone) {{
            tl.fromTo(phone, {{ opacity: 0, y: 24, scale: 0.96 }}, {{ opacity: 1, y: 0, scale: 1, duration: 0.65, ease: 'power3.out' }}, t);
            tl.to(phone, {{ scale: 1.03, duration: Math.max(1.5, d - 1.0), ease: 'none' }}, t + 0.65);
          }}
          var items = s.querySelectorAll('.anim-item');
          items.forEach(function(el, k) {{
            tl.fromTo(el, {{ opacity: 0, y: 18 }}, {{ opacity: 1, y: 0, duration: 0.45, ease: 'power2.out' }}, t + 0.08 * k);
          }});
          var rings = s.querySelectorAll('.spot-ring');
          if (rings.length > 0) {{
            rings.forEach(function(ring, k) {{
              tl.fromTo(ring, {{ opacity: 0, scale: 0.96 }}, {{ opacity: 1, scale: 1, duration: 0.35, ease: 'power2.out' }}, t + 0.4 + k * 0.45);
            }});
          }}
          if ({idx} < {total}) {{
            tl.set(s, {{ opacity: 0 }}, t + d - 0.02);
          }}
        }})();
        """
        for idx in range(1, total + 1)
    )

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <title>검증 브리핑</title>
  <script src="gsap.min.js"></script>
  <style>
    {font_faces}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1920px;
      height: 1080px;
      overflow: hidden;
      background: #F6F6F3;
      color: #141414;
      font-family: 'Pretendard', -apple-system, 'Apple SD Gothic Neo', sans-serif;
      word-break: keep-all;
      -webkit-font-smoothing: antialiased;
    }}
    #stage {{
      position: relative;
      width: 1920px;
      height: 1080px;
      background: #F6F6F3;
      overflow: hidden;
    }}
    .clip.scene {{
      position: absolute;
      inset: 0;
      width: 1920px;
      height: 1080px;
      padding: 72px 88px 68px;
      opacity: 0;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      background: #F6F6F3;
    }}
    .meta-bar {{
      display: flex;
      align-items: center;
      gap: 24px;
      font-size: 18px;
      font-weight: 600;
      letter-spacing: 0.04em;
      color: #8A8A82;
      padding-bottom: 16px;
      border-bottom: 1px solid #E2E2DC;
    }}
    .meta-index {{ color: #D9383A; font-weight: 700; }}
    .meta-label {{ color: #141414; font-weight: 700; }}
    .meta-cat {{ margin-left: auto; color: #5C5C57; }}
    .hairline {{ height: 1px; background: #E2E2DC; width: 100%; margin: 28px 0; }}
    .kicker {{
      font-size: 15px;
      font-weight: 700;
      letter-spacing: 0.08em;
      color: #8A8A82;
      text-transform: uppercase;
      margin-bottom: 8px;
    }}
    .hero-title {{
      font-size: 64px;
      font-weight: 700;
      line-height: 1.18;
      letter-spacing: -0.025em;
      color: #141414;
      margin-top: 28px;
    }}
    .hero-title.compact {{ font-size: 52px; margin-top: 22px; }}
    .hero-sub {{
      font-size: 24px;
      line-height: 1.5;
      color: #5C5C57;
      margin-top: 20px;
      max-width: 1400px;
    }}
    .title-wrap, .tokens-wrap, .map-wrap {{
      flex: 1;
      display: flex;
      flex-direction: column;
    }}
    .three-cols {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 48px;
      margin-top: 12px;
      flex: 1;
    }}
    .ed-col {{
      border-right: 1px solid #E2E2DC;
      padding-right: 40px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }}
    .ed-col:last-child {{ border-right: none; padding-right: 0; }}
    .col-num {{
      font-size: 44px;
      font-weight: 700;
      color: #D9383A;
      line-height: 1;
      margin-bottom: 6px;
    }}
    .col-title, .kw-term {{
      font-size: 28px;
      font-weight: 700;
      line-height: 1.3;
      color: #141414;
    }}
    .kw-src {{
      font-size: 18px;
      font-weight: 600;
      color: #5C5C57;
    }}
    .col-body {{
      font-size: 22px;
      line-height: 1.55;
      color: #3A3A36;
    }}
    .split-layout {{
      flex: 1;
      display: grid;
      grid-template-columns: 740px 1fr;
      gap: 72px;
      align-items: center;
      min-height: 0;
    }}
    .left-stage {{
      height: 860px;
      display: flex;
      align-items: center;
      justify-content: center;
      background: #ECECE7;
      border-radius: 28px;
      padding: 28px;
    }}
    .phone-shell {{
      height: 100%;
      aspect-ratio: 1206 / 2622;
      max-height: 804px;
      background: #1B1B1B;
      border-radius: 44px;
      padding: 12px;
      box-shadow: 0 24px 60px rgba(20, 20, 20, 0.14);
    }}
    .phone-screen {{
      position: relative;
      width: 100%;
      height: 100%;
      border-radius: 34px;
      overflow: hidden;
      background: #FFFFFF;
    }}
    .phone-screen img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}
    .spot-svg {{
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
    }}
    .right-editorial {{
      height: 860px;
      display: flex;
      flex-direction: column;
      justify-content: flex-start;
    }}
    .screen-headline {{
      font-size: 48px;
      font-weight: 700;
      line-height: 1.24;
      letter-spacing: -0.02em;
      color: #141414;
      margin-top: 28px;
    }}
    .keyword-block {{
      margin-top: 34px;
      padding: 22px 0;
      border-top: 1px solid #E2E2DC;
      border-bottom: 1px solid #E2E2DC;
    }}
    .keyword-title {{
      font-size: 28px;
      font-weight: 700;
      color: #D9383A;
      line-height: 1.35;
    }}
    .diag-block {{ margin-top: 28px; }}
    .diag-text {{
      font-size: 24px;
      line-height: 1.55;
      color: #141414;
      font-weight: 500;
    }}
    .ref-block {{ margin-top: 26px; }}
    .ref-text {{
      font-size: 21px;
      line-height: 1.52;
      color: #5C5C57;
    }}
    .caption-strip {{
      margin-top: auto;
      padding-top: 18px;
      border-top: 1px solid #E2E2DC;
      font-size: 20px;
      color: #5C5C57;
      line-height: 1.45;
    }}
    .map-headline {{
      font-size: 44px;
      font-weight: 700;
      margin-top: 20px;
      letter-spacing: -0.02em;
    }}
    .map-row {{
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 28px;
      margin-top: 26px;
      height: 510px;
    }}
    .map-item {{
      height: 100%;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
    }}
    .map-item .phone-shell {{
      height: 458px;
      padding: 8px;
      border-radius: 30px;
    }}
    .map-item .phone-screen {{ border-radius: 22px; }}
    .map-cap {{ font-size: 20px; font-weight: 700; color: #141414; }}
    .map-arrow {{ font-size: 32px; font-weight: 700; color: #D9383A; }}
    .map-findings {{
      margin-top: auto;
      border-top: 1px solid #E2E2DC;
      padding-top: 20px;
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 32px;
    }}
    .map-finding {{
      display: flex;
      gap: 14px;
      font-size: 19px;
      line-height: 1.48;
      color: #2A2A27;
    }}
    .map-finding strong {{ color: #D9383A; font-size: 20px; flex: none; }}
    .token-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 40px;
      margin-top: 24px;
    }}
    .token-stat {{
      background: #ECECE7;
      padding: 24px 28px;
      border-radius: 16px;
    }}
    .token-val {{ font-size: 23px; font-weight: 700; color: #141414; line-height: 1.4; }}
    .token-reason {{ font-size: 19px; color: #5C5C57; margin-top: 8px; line-height: 1.45; }}
    .token-why {{ margin-top: 22px; }}
    .token-why p {{ font-size: 21px; line-height: 1.5; color: #2A2A27; }}
    .footer {{
      display: flex;
      justify-content: space-between;
      font-size: 16px;
      color: #8A8A82;
      padding-top: 14px;
      border-top: 1px solid #E2E2DC;
    }}
  </style>
</head>
<body>
  <div id="stage" data-composition-id="briefing" data-start="0" data-duration="{total_dur:.2f}" data-width="1920" data-height="1080">
    {sections_html}
  </div>
  <script>
    const tl = gsap.timeline({{ paused: true }});
    {timeline_js}
    window.__timelines = window.__timelines || {{}};
    window.__timelines["briefing"] = tl;
  </script>
</body>
</html>
"""


def write_companion_markdown(base_dir, slides, timeline):
    lines = ["# 검증 브리핑 (맑은예약 v2)", ""]
    for idx, slide in enumerate(slides, start=1):
        kind = slide.get("type", "screen")
        ts = timeline[idx - 1][0]
        mm, ss = divmod(int(ts), 60)
        stamp = f"{mm:02d}:{ss:02d}"
        if kind == "title":
            lines.extend([f"## {stamp} · 요약", "", slide.get("subtitle", ""), ""])
            for item in slide.get("top_issues", []):
                lines.append(f"- **{item.get('title', '')}**: {item.get('detail', '')}")
            lines.append("")
        elif kind == "screen":
            lines.extend([
                f"## {stamp} · {slide.get('screen_label', '')}",
                f"- **헤드라인**: {slide.get('headline', '').replace(chr(10), ' ')}",
                f"- **적발된 문제**: {slide.get('problem', '')}",
                f"- **현업 표준 키워드·원리**: {slide.get('keywords', '')}",
                f"- **레퍼런스 사례**: {slide.get('reference', '')}",
                f"- **다음에 바로 쓸 한 줄 지시어**: {slide.get('prompt', '')}",
                "",
            ])
        elif kind == "map":
            lines.extend([f"## {stamp} · 화면 맵 전체 점검", ""])
            for note in slide.get("findings", []):
                lines.append(f"- {note}")
            lines.append("")
        elif kind == "keywords":
            lines.extend([f"## {stamp} · 오늘 챙길 키워드 3개", ""])
            for item in slide.get("items", []):
                term = item.get("term", "").replace("\n", " ")
                lines.append(f"- **{term}** ({item.get('source', '')}): {item.get('summary', '')}")
            lines.append("")
        elif kind == "tokens":
            lines.extend([f"## {stamp} · 토큰 모니터링 및 스크립트화 후보", ""])
            for st in slide.get("stages", []):
                lines.append(f"- **{st.get('name', '')}**: {st.get('usage', '')} ({st.get('reason', '')})")
            lines.append(f"- **원인 및 절감**: {slide.get('analysis', '')}")
            for cand in slide.get("script_candidates", []):
                lines.append(f"- **스크립트 후보: {cand.get('title', '')}**: {cand.get('effect', '')}")
            lines.append("")
    (base_dir / "briefing.md").write_text("\n".join(lines), encoding="utf-8")


def build_video(spec_path, keep_src=False):
    spec_path = spec_path.resolve()
    base_dir = spec_path.parent
    data = json.loads(spec_path.read_text(encoding="utf-8"))
    slides = data.get("slides", [])
    if not slides:
        raise RuntimeError("briefing.json에 slides가 없습니다.")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool}가 필요합니다.")

    voice = data.get("voice", "ko-KR-SunHiNeural")
    if voice in ("Yuna", "ko-KR-HyunsuMultilingualNeural"):
        voice = "ko-KR-SunHiNeural"
    rate = data.get("rate", "+6%")
    if isinstance(rate, int):
        rate = "+6%"

    out_mp4 = (base_dir / data.get("output", "briefing.mp4")).resolve()
    hf_cmd = find_hyperframes_cmd()

    src_dir = base_dir / "video_src"
    if keep_src:
        workdir_ctx = None
        if src_dir.exists():
            shutil.rmtree(src_dir)
        src_dir.mkdir(parents=True)
        workdir = src_dir
    else:
        workdir_ctx = TemporaryDirectory(prefix="geomjeung-hf-")
        workdir = Path(workdir_ctx.name)

    try:
        assets_dir = workdir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        ensure_gsap(workdir / "gsap.min.js")
        font_map = copy_fonts(base_dir, workdir / "fonts")

        narration_mp3, timeline, total_dur = synthesize_audio(slides, workdir, voice, rate)
        html_doc = build_html_document(slides, timeline, total_dur, font_map, base_dir, assets_dir)
        html_path = workdir / "index.html"
        html_path.write_text(html_doc, encoding="utf-8")

        silent_mp4 = workdir / "silent.mp4"
        subprocess.run(
            [*hf_cmd, "render", "-c", str(html_path), "-o", str(silent_mp4), "--fps", "30", "--quality", "standard"],
            cwd=str(workdir),
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(silent_mp4),
                "-i", str(narration_mp3),
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", "-shortest",
                str(out_mp4),
            ],
            check=True,
        )
        write_companion_markdown(base_dir, slides, timeline)
    finally:
        if workdir_ctx is not None:
            workdir_ctx.cleanup()

    return out_mp4


def main():
    parser = argparse.ArgumentParser(description="HyperFrames + edge-tts로 16:9 검증 브리핑 영상(briefing.mp4)과 briefing.md를 생성합니다.")
    parser.add_argument("briefing_json", type=Path, help="briefing.json 경로")
    parser.add_argument("--keep-src", action="store_true", help="생성된 HyperFrames HTML/에셋 폴더(video_src/)를 보존합니다.")
    parser.add_argument("--keep-frames", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        out_mp4 = build_video(args.briefing_json, keep_src=args.keep_src)
        print(out_mp4)
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
