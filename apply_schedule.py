"""드라이브 일정 이미지에서 옮겨 적은 일정을 docs/events.json에 반영한다.

디시가 자동 접속을 막는 동안 갤러리 원문 대신 쓴다. 이상하면 파일을 되돌리고 올리지 않는다.

사용법: python apply_schedule.py [일정.txt] --date 2026-12-31 [--notices 공지.txt] [--publish] [--allow-remove]
        일정.txt 없이 --notices만 주면 사녹·사운드체크만 반영한다.
공지.txt: 프롬 공지 목록의 제목을 한 줄에 하나씩 그대로. 사운드체크가 확인된 공연은 '사운드체크 2027-01-23'
일정.txt: 저장소의 schedule.txt는 첫 줄이 '날짜 2026-12-31'. '[오프라인]' 줄 아래에 오프라인 일정, '[콘텐츠]' 줄 아래에 콘텐츠 일정을 한 줄에 하나씩
          예) 1/23 토 18시 [2nd 팬미팅 FROMIS ON AIR : 친구] Day 1
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from gallery import BASE, DAY_LINE, DRIVE, TITLE
from sync import NOTICES_FILE, YEAREND, apply_notices, classify, show_name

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
        if not line or re.fullmatch(r"날짜 \d{4}-\d{2}-\d{2}", line):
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


def parse_notices(text, today):
    """공지 제목에서 사녹(제목 앞 날짜)과 사운드체크를 꺼낸다. 최근 한 달 안의 것부터만 본다."""
    records, unknown = [], []
    oldest = (datetime.fromisoformat(today) - timedelta(days=30)).strftime("%Y-%m-%d")
    newest = (datetime.fromisoformat(today) + timedelta(days=365)).strftime("%Y-%m-%d")
    for line in filter(None, (raw.strip() for raw in text.splitlines())):
        sound = re.fullmatch(r"사운드체크 (\d{4}-\d{2}-\d{2})", line)
        title = re.match(r"(\d{6})\s+fromis_9\b.*사전 ?녹화", line, re.I)
        if not sound and not title:
            continue
        day = datetime.strptime(sound.group(1), "%Y-%m-%d") if sound else datetime.strptime(title.group(1), "%y%m%d")
        day = day.strftime("%Y-%m-%d")
        if day > newest:
            raise ValueError(f"날짜가 너무 멂: {line}")
        if day < oldest:
            continue
        if sound:
            records.append({"d": day, "sc": 1})
            continue
        yearend = YEAREND.search(line)
        show = yearend.group(0) if yearend else show_name(line)
        if show:
            records.append({"d": day, "show": show})
        else:
            unknown.append(line)
    return records, unknown


def git(*args):
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise RuntimeError(f"git {args[0]} 실패: {done.stderr.strip()}")
    return done.stdout.strip()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("file", nargs="?")
    parser.add_argument("--notices", help="프롬 공지 제목을 옮겨 적은 파일")
    parser.add_argument("--date", required=True, help="이미지 이름의 날짜 (YYYY-MM-DD)")
    parser.add_argument("--publish", action="store_true", help="커밋하고 GitHub에 올린다")
    parser.add_argument("--allow-remove", action="store_true", help="사라진 일정을 확인한 뒤에만 쓴다")
    args = parser.parse_args()
    now = datetime.now(KST)
    today = now.date().isoformat()
    if args.date != today:
        sys.exit(f"중단: 오늘({today}) 이미지가 아님 ({args.date})")
    if not args.file and not args.notices:
        sys.exit("중단: 일정 파일이나 --notices가 필요함")
    lines = schedule_lines(Path(args.file).read_text(encoding="utf-8-sig")) if args.file else None
    found, unknown = parse_notices(Path(args.notices).read_text(encoding="utf-8-sig"), today) if args.notices else ([], [])

    if args.publish:
        if git("rev-parse", "--abbrev-ref", "HEAD") != "main" or git("diff", "--cached", "--name-only") or git("status", "--porcelain", "docs/events.json", "notices.json"):
            sys.exit("중단: main 브랜치가 아니거나 커밋하지 않은 일정 변경이 있음")
        git("pull", "--ff-only")
        if git("rev-list", "origin/main..HEAD"):
            sys.exit("중단: 아직 올리지 않은 다른 커밋이 있음")

    original = OUT.read_bytes()
    old = json.loads(original)
    before = NOTICES_FILE.read_bytes() if NOTICES_FILE.exists() else None
    records = json.loads(before) if before else []
    fresh = [r for i, r in enumerate(found) if r not in records and r not in found[:i]]
    if fresh:
        records = sorted(records + fresh, key=lambda r: r["d"])
        NOTICES_FILE.write_text(json.dumps(records, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    problem = None
    if lines is not None:
        problem = apply_lines(lines, old, now, today, args.allow_remove)
    elif fresh:
        apply_notices(old["events"], records)
        OUT.write_text(json.dumps(old, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if problem:
        OUT.write_bytes(original)
        if before is not None:
            NOTICES_FILE.write_bytes(before)
        elif fresh:
            NOTICES_FILE.unlink()
        sys.exit("중단, 올리지 않음 - " + problem)
    waiting = apply_notices(json.loads(OUT.read_bytes())["events"], records)
    for r in fresh:
        print(f"새로 확인: {r['d']} {r.get('show', '')} {'사운드체크' if r.get('sc') else '사녹'}: "
              + ("기록함 (일정이 목록에 생기면 자동으로 붙음)" if r in waiting else "반영됨"))
    for line in unknown:
        print(f"확인 필요 (모르는 방송의 사녹): {line}")

    if args.publish:
        paths = ["docs/events.json"] + (["notices.json"] if fresh else [])
        git("add", *paths)
        if not git("diff", "--cached", "--name-only"):
            print("바뀐 내용이 없어 올리지 않음")
            return
        git("commit", "-m", f"{'드라이브 일정' if args.file else '프롬 공지'} 반영 {today}", "--", *paths)
        git("push", "origin", "main")
        print("GitHub에 올림:", git("rev-parse", "--short", "HEAD"))


def apply_lines(lines, old, now, today, allow_remove):
    """일정을 동기화하고, 문제가 있으면 그 이유를 돌려준다."""
    post = {"number": (old.get("gallery") or {}).get("number", 0), "postedAt": now.isoformat(timespec="seconds"),
            "morningDate": today, "foundIn": DRIVE, "schedule": "\n".join(lines),
            "url": f"{BASE}/mgallery/board/lists/?" + urlencode({"id": "fromis", "s_type": "search_subject", "s_keyword": TITLE})}
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "post.json"
        source.write_text(json.dumps(post, ensure_ascii=False), encoding="utf-8")
        done = subprocess.run([sys.executable, "sync.py"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "OFF_OUT": "docs/events.json", "GALLERY_POST": str(source), "PYTHONIOENCODING": "utf-8"})
    if done.returncode:
        return "동기화 실패: " + done.stderr.strip()[-400:]
    new = json.loads(OUT.read_bytes())
    if new["calendar"]["status"] != "ok":  # 이 실행 환경의 접속 문제를 사이트에 '캘린더 확인 실패'로 올리지 않는다
        return "구글 캘린더 접속 실패: " + new["calendar"].get("error", "")
    if new["gallery"]["status"] != "ok":
        return "일정 해석 실패: " + new["gallery"].get("error", "")
    gone = missing_future(old["events"], new["events"], today)
    if gone and not allow_remove:
        return "앞으로의 일정이 사라짐 (취소인지 잘못 읽은 것인지 확인 필요): " + ", ".join(f"{e['d']} {e['t']}" for e in gone)
    print(done.stdout)
    return None


if __name__ == "__main__":
    main()
