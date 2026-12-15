#!/usr/bin/env python3
import argparse
from datetime import date
import json
from pathlib import Path
import re
import shutil
import subprocess

from capture import run_name, save_report
from preview import screenshot_size


def slugify_label(value):
    cleaned = re.sub(r"[^\w가-힣-]+", "-", value.strip(), flags=re.UNICODE).strip("-_")
    return cleaned or "screen"


def create_run_directory(out_root, name):
    day = out_root / date.today().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        directory = day / (name if index == 1 else f"{name}-{index}")
        try:
            directory.mkdir()
            return directory
        except FileExistsError:
            index += 1


def capture_ios(destination):
    if not shutil.which("xcrun"):
        raise RuntimeError("xcrun 명령을 찾을 수 없습니다. Xcode CLI 도구를 확인하세요.")
    result = subprocess.run(
        ["xcrun", "simctl", "io", "booted", "screenshot", str(destination)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "부팅된 iOS 시뮬레이터에서 스크린샷을 찍지 못했습니다.")


def capture_android(destination):
    if not shutil.which("adb"):
        raise RuntimeError("adb 명령을 찾을 수 없습니다. Android SDK platform-tools를 확인하세요.")
    result = subprocess.run(
        ["adb", "exec-out", "screencap", "-p"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    if result.returncode != 0 or not result.stdout:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or "연결된 Android 기기나 에뮬레이터에서 스크린샷을 찍지 못했습니다.")
    destination.write_bytes(result.stdout)


def load_or_init_report(directory, url):
    report_path = directory / "report.json"
    if report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if isinstance(report, dict) and isinstance(report.get("captures"), list):
            return report, report_path
    report = {
        "target": "screen",
        "url": url,
        "expected_url": url,
        "captures": [],
        "stage": "awaiting_review",
        "report": str(report_path),
    }
    return report, report_path


def next_filename(directory, index, label, pixels):
    width, height = pixels
    safe_label = slugify_label(label)
    return directory / f"{index:02d}-{safe_label}-{width}x{height}.png"


def make_entry(label, pixels, image_path):
    return {
        "screen_label": label,
        "requested": list(pixels),
        "screen": list(pixels),
        "viewport": list(pixels),
        "status": "captured",
        "screenshot": str(image_path.resolve()),
        "layout": {"page_overflow_px": 0, "text": []},
        "review": None,
        "issues": [],
    }


def main():
    parser = argparse.ArgumentParser(description="모바일 앱 화면을 캡처하거나 가져와 검증맨 report.json에 추가합니다.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--platform", choices=["ios", "android"], help="시뮬레이터/기기 플랫폼")
    source.add_argument("--from-files", nargs="+", type=Path, help="기존 PNG 스크린샷 경로 목록")

    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--name", type=run_name, help="새 검사 이름 (예: onboarding-flow)")
    target.add_argument("--append", type=Path, help="화면을 추가할 기존 검사 폴더 경로")

    parser.add_argument("--screen", default="screen", help="화면 이름 또는 단계 라벨 (예: 01-로그인)")
    parser.add_argument("--out-root", type=Path, default=None, help="결과 루트 폴더 (기본: ./.geomjeung)")
    args = parser.parse_args()

    out_root = (args.out_root if args.out_root else Path.cwd() / ".geomjeung").resolve()
    try:
        if args.append:
            directory = args.append.resolve()
            if not directory.is_dir():
                raise RuntimeError(f"기존 검사 폴더를 찾을 수 없습니다: {directory}")
        else:
            directory = create_run_directory(out_root, args.name)

        url = f"app://{args.platform}" if args.platform else "app://import"
        report, report_path = load_or_init_report(directory, url)
        start_index = len(report["captures"]) + 1

        if args.platform:
            temp_shot = directory / ".tmp-capture.png"
            try:
                if args.platform == "ios":
                    capture_ios(temp_shot)
                else:
                    capture_android(temp_shot)
                pixels = screenshot_size(temp_shot)
                if not pixels:
                    raise RuntimeError("캡처된 파일이 올바른 PNG 이미지가 아닙니다.")
                final_path = next_filename(directory, start_index, args.screen, pixels)
                temp_shot.replace(final_path)
            except Exception:
                temp_shot.unlink(missing_ok=True)
                raise
            report["captures"].append(make_entry(args.screen, pixels, final_path))
        else:
            for offset, src in enumerate(args.from_files):
                src_path = src.resolve()
                if not src_path.is_file():
                    raise RuntimeError(f"스크린샷 파일을 찾을 수 없습니다: {src_path}")
                pixels = screenshot_size(src_path)
                if not pixels:
                    raise RuntimeError(f"올바른 PNG 이미지가 아닙니다: {src_path}")
                label = args.screen if len(args.from_files) == 1 else f"{args.screen}-{offset + 1}"
                final_path = next_filename(directory, start_index + offset, label, pixels)
                shutil.copyfile(src_path, final_path)
                report["captures"].append(make_entry(label, pixels, final_path))

        report["stage"] = "awaiting_review"
        save_report(report_path, report)
        print(directory)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
