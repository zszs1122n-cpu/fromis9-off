"""드라이브 일정 이미지에서 옮겨 적은 일정을 docs/events.json에 반영한다.

디시가 자동 접속을 막는 동안 갤러리 원문 대신 쓴다. 이상하면 파일을 되돌리고 올리지 않는다.

사용법: python apply_schedule.py 일정.txt --date 2026-12-31 [--publish] [--allow-remove]
일정.txt: '[오프라인]' 줄 아래에 오프라인 일정, '[콘텐츠]' 줄 아래에 콘텐츠 일정을 한 줄에 하나씩
          예) 1/23 토 18시 [2nd 팬미팅 FROMIS ON AIR : 친구] Day 1
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from gallery import BASE, DAY_LINE, DRIVE, TITLE
from sync import classify

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "docs" / "events.json"
KST = timezone(timedelta(hours=9))


def schedule_lines(text):
    """반영할 일정 줄만 고른다. 콘텐츠 일정은 가요대축제 같은 무대만 오프로 본다."""
    section, lines, offline = None, [], 0
    for raw in text.splitlines():
        line = raw.strip()
        if line in ("[오프라인]", "[콘텐츠]"):
            section = line
            continue
        if not line:
            continue
        match = DAY_LINE.match(line)
        if section is None or not match:
            raise ValueError(f"형식이 다른 줄: {line}")
        if section == "[오프라인]":
            offline += 1
            lines.append(line)
        elif classify(match.group(5)) in ("music", "festival"):
            lines.append(line)
    if not offline:
        raise ValueError("오프라인 일정이 하나도 없음")
    return lines


def missing_future(before, after, today):
    """앞으로의 갤러리 일정 중 이번 반영으로 사라지는 것."""
    return [e for k, e in before.items() if e.get("source") == "gallery" and e["d"] >= today and k not in after]


def git(*args):
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise RuntimeError(f"git {args[0]} 실패: {done.stderr.strip()}")
    return done.stdout.strip()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("file")
    parser.add_argument("--date", required=True, help="이미지 이름의 날짜 (YYYY-MM-DD)")
    parser.add_argument("--publish", action="store_true", help="커밋하고 GitHub에 올린다")
    parser.add_argument("--allow-remove", action="store_true", help="사라진 일정을 확인한 뒤에만 쓴다")
    args = parser.parse_args()
    now = datetime.now(KST)
    today = now.date().isoformat()
    if args.date != today:
        sys.exit(f"중단: 오늘({today}) 이미지가 아님 ({args.date})")
    lines = schedule_lines(Path(args.file).read_text(encoding="utf-8-sig"))

    if args.publish:
        if git("rev-parse", "--abbrev-ref", "HEAD") != "main" or git("diff", "--cached", "--name-only") or git("status", "--porcelain", "docs/events.json"):
            sys.exit("중단: main 브랜치가 아니거나 커밋하지 않은 일정 변경이 있음")
        git("pull", "--ff-only")
        if git("rev-list", "origin/main..HEAD"):
            sys.exit("중단: 아직 올리지 않은 다른 커밋이 있음")

    original = OUT.read_bytes()
    old = json.loads(original)
    post = {"number": (old.get("gallery") or {}).get("number", 0), "postedAt": now.isoformat(timespec="seconds"),
            "morningDate": today, "foundIn": DRIVE, "schedule": "\n".join(lines),
            "url": f"{BASE}/mgallery/board/lists/?" + urlencode({"id": "fromis", "s_type": "search_subject", "s_keyword": TITLE})}
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "post.json"
        source.write_text(json.dumps(post, ensure_ascii=False), encoding="utf-8")
        done = subprocess.run([sys.executable, "sync.py"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "OFF_OUT": "docs/events.json", "GALLERY_POST": str(source), "PYTHONIOENCODING": "utf-8"})
    problem = None
    if done.returncode:
        problem = "동기화 실패: " + done.stderr.strip()[-400:]
    else:
        new = json.loads(OUT.read_bytes())
        gone = missing_future(old["events"], new["events"], today)
        if new["gallery"]["status"] != "ok":
            problem = "일정 해석 실패: " + new["gallery"].get("error", "")
        elif gone and not args.allow_remove:
            problem = "앞으로의 일정이 사라짐 (취소인지 잘못 읽은 것인지 확인 필요): " + ", ".join(f"{e['d']} {e['t']}" for e in gone)
    if problem:
        OUT.write_bytes(original)
        sys.exit("중단, 올리지 않음 - " + problem)
    print(done.stdout)

    if args.publish:
        git("add", "docs/events.json")
        git("commit", "-m", f"드라이브 일정 반영 {today}", "--", "docs/events.json")
        git("push", "origin", "main")
        print("GitHub에 올림:", git("rev-parse", "--short", "HEAD"))


if __name__ == "__main__":
    main()
