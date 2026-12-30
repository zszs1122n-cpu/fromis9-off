import unittest
from datetime import datetime
from unittest.mock import patch

import gallery
from apply_schedule import missing_future, parse_notices, schedule_lines
from sync import apply_notices, classify, mark_yearend


SCHEDULE = """10/7 수 19시 유튜브 [워크맨 워크돌 EP.29] : 지원
10/8 목 19시 [호서대학교 아산캠퍼스 축제]
10/8 목 [아주대학교 축제]
10/9 금 14시 [뮤지컬 헬스키친] : 지원
? 10/12 월 17시 유튜브 [이단장 시즌2 EP.7] : 채영
10/12 월 22시30분 MBC every1 [계약결혼 3회] : 채영 MC
10/25 일 [2026 fromis_9 ASIA TOUR TOMORROW GLOW.] TAIPEI
11/14 토 [2026 fromis_9 ASIA TOUR TOMORROW GLOW.] TOKYO 1일차
11/15 일 [2026 fromis_9 ASIA TOUR TOMORROW GLOW.] TOKYO 2일차
11/22 일 [2026 fromis_9 ASIA TOUR TOMORROW GLOW.] HONG KONG"""
POST = {"postedAt": "2026-10-06T00:07:31+09:00", "number": 3068576,
        "url": "https://gall.dcinside.com/mgallery/board/view/?id=fromis&no=3068576",
        "foundIn": "개념글", "schedule": SCHEDULE}
NOW = datetime(2026, 10, 7, 9, tzinfo=gallery.KST)


def post_html(schedule=SCHEDULE, end=True, media=""):
    lines = "".join(f"<div><span>{line}</span></div>" for line in schedule.splitlines())
    return ('<span class="title_subject">앞으로 일정 스케줄</span>'
            '<div class="gall_writer" data-nick="필굿"></div>'
            '<span class="gall_date">2026.10.06 00:07:31</span>'
            '<div class="write_div"><div>ㅡㅡㅡㅡㅡㅡㅡㅡ</div>' + lines +
            ('<div>ㅡㅡㅡㅡㅡㅡㅡㅡ</div>' if end else '') + media + '</div>')


def listing(rows):
    return '<table class="gall_list">' + ''.join(
        f'<tr class="ub-content"><td class="gall_num">{no}</td>'
        f'<td class="gall_tit"><a><em></em>{title}</a></td>'
        f'<td class="gall_writer" data-nick="{nick}"></td>'
        f'<td class="gall_date" title="{date}"></td></tr>'
        for no, title, nick, date in rows) + '</table>'


class GalleryTests(unittest.TestCase):
    def test_real_schedule_filters_broadcasts_and_has_seven_offline_entries(self):
        events = gallery.offline_events(POST, '2026-10-07', classify)
        self.assertEqual(len(events), 7)
        self.assertEqual(sum(e['c'] == 'campus' for e in events.values()), 2)
        self.assertEqual(sum(e['c'] == 'concert' for e in events.values()), 4)
        self.assertEqual(next(e for e in events.values() if e['c'] == 'musical')['time'], '14:00')
        self.assertTrue(all(e.get('sc') is False for e in events.values() if e['c'] == 'concert'))

    def test_exact_author_title_and_newest_timestamp_number(self):
        rows = [(10, gallery.TITLE, gallery.AUTHOR, '2026-10-06 00:07:31'),
                (11, gallery.TITLE, gallery.AUTHOR, '2026-10-06 00:07:31'),
                (12, gallery.TITLE + ' 수정', gallery.AUTHOR, '2026-10-07 01:00:00'),
                (13, gallery.TITLE, '다른 작성자', '2026-10-07 01:00:00')]
        candidates = gallery.list_candidates(listing(rows))
        self.assertEqual([c['number'] for c in candidates], [10, 11])
        self.assertEqual(max(candidates, key=lambda c: (c['posted'], c['number']))['number'], 11)

    def test_fallback_order_and_stop_after_recommended_match(self):
        calls = []
        def fetch(url):
            calls.append(url)
            if '/view/' in url:
                return post_html()
            return listing([(3068576, gallery.TITLE, gallery.AUTHOR, '2026-10-06 00:07:31')])
        post = gallery.find_latest(fetch)
        self.assertEqual(post['foundIn'], '개념글')
        self.assertEqual(len(calls), 2)
        self.assertIn('exception_mode=recommend', calls[0])
        calls.clear()
        def fetch_empty(url):
            calls.append(url)
            if 'bing.com' in url:
                return '<rss><channel/></rss>'
            return listing([])
        with self.assertRaises(gallery.GalleryError):
            gallery.find_latest(fetch_empty)
        self.assertEqual(len(calls), 3)
        self.assertIn('exception_mode=recommend', calls[0])
        self.assertNotIn('exception_mode', calls[1])
        self.assertIn('bing.com', calls[2])

    def test_found_post_incomplete_body_is_reported_without_older_fallback(self):
        def fetch(url):
            if '/view/' in url:
                return post_html(end=False)
            return listing([(3068576, gallery.TITLE, gallery.AUTHOR, '2026-10-06 00:07:31')])
        with self.assertRaisesRegex(gallery.GalleryError, '최신 글은 확인했으나 전체 본문 확보 실패'):
            gallery.find_latest(fetch)

    def test_content_images_rejected_preview_thumbnails_ignored(self):
        candidate = {'number': 3068576}
        with self.assertRaises(gallery.GalleryError):
            gallery.read_post(candidate, lambda _: post_html(media='<img src="schedule.png">'))
        result = gallery.read_post(candidate, lambda _: post_html(media='<div class="og-div"><img src="preview.png"></div>'))
        self.assertIn('호서대학교', result['schedule'])

    def test_dates_weekdays_uncertainty_and_year_rollover(self):
        with self.assertRaises(gallery.GalleryError):
            gallery.offline_events({**POST, 'schedule': '10/8 금 [아주대학교 축제]'}, '2026-10-07', classify)
        events = gallery.offline_events({**POST, 'schedule': '? 10/8 목 [아주대학교 축제]'}, '2026-10-07', classify)
        self.assertEqual(events, {})
        events = gallery.offline_events({**POST, 'postedAt': '2026-12-31T23:30:00+09:00', 'schedule': '1/1 금 [뮤지컬 헬스키친] : 지원'}, '2027-01-01', classify)
        self.assertEqual(next(iter(events.values()))['d'], '2027-01-01')

    def test_december_post_with_next_year_typo_and_unconfirmed_time(self):
        post = {**POST, 'postedAt': '2026-12-31T00:17:37+09:00', 'schedule': """1/5 월 22시30분 MBC every1 [계약결혼 15회] : 채영 MC
2/14 일 18시 [2nd 팬미팅 FROMIS ON AIR : 친구] IN BANGKOK
2/22 월 18시(미확정) [2nd 팬미팅 FROMIS ON AIR : 친구] IN JAPAN Day 2"""}
        events = sorted(gallery.offline_events(post, '2026-12-31', classify).values(), key=lambda e: e['d'])
        self.assertEqual([(e['d'], e['c'], e.get('time')) for e in events],
                         [('2027-02-14', 'fanmeeting', '18:00'), ('2027-02-22', 'fanmeeting', None)])
        self.assertEqual(events[1]['t'], '2nd 팬미팅 FROMIS ON AIR 친구 IN JAPAN Day 2')

    def test_drive_schedule_keeps_offline_and_yearend_only(self):
        text = """날짜 2026-12-31
[오프라인]
1/23 토 18시 [2nd 팬미팅 FROMIS ON AIR : 친구] Day 1
[콘텐츠]
12/31 목 20시50분 MBC [가요대제전]
1/1 금 18시 [워크맨] : 지원
1/7 목 18시 [프로미스나인 팬미팅 다시보기]"""
        self.assertEqual(schedule_lines(text), ['1/23 토 18시 [2nd 팬미팅 FROMIS ON AIR : 친구] Day 1',
                                                '12/31 목 20시50분 MBC [가요대제전]'])
        for bad in ('[오프라인]\n[콘텐츠]\n1/1 금 18시 [워크맨]', '[오프라인]\n읽을 수 없는 줄', '1/23 토 18시 [팬미팅]'):
            with self.assertRaises(ValueError):
                schedule_lines(bad)

    def test_official_notice_titles_become_records(self):
        text = """261231 fromis_9 MBC 2026 가요대제전 본방송 참여 안내
261230 fromis_9 송하영 MBC 2026 가요대제전 사전녹화 참여 안내
fromis_9 2nd FANMEETING [FROMIS ON AIR : 친구] 상세 안내
사운드체크 2027-01-23
261229 fromis_9 MBC 쇼음악중심 사전녹화, 본방송(MC석) 및 미니팬미팅 참여 안내
261228 fromis_9 JTBC 처음보는방송 사전녹화 참여 안내
260730 fromis_9 Mnet 엠카운트다운 본방송 참여 안내
260723 fromis_9 Mnet 엠카운트다운 사전녹화 및 본방송 참여 안내"""
        records, unknown = parse_notices(text, '2026-12-31')
        self.assertEqual(records, [{'d': '2026-12-30', 'show': '가요대제전'}, {'d': '2027-01-23', 'sc': 1}, {'d': '2026-12-29', 'show': '쇼! 음악중심'}])
        self.assertEqual(len(unknown), 1)
        for bad in ('사운드체크 2027-02-30', '261330 fromis_9 KBS 뮤직뱅크 사전녹화 참여 안내', '사운드체크 2029-01-23'):
            with self.assertRaises(ValueError):
                parse_notices(bad, '2026-12-31')

    def test_notices_attach_to_the_nearest_broadcast(self):
        live = {'d': '2027-01-09', 't': '[새 노래] 1주차 쇼! 음악중심 본방', 'c': 'music', 'n': '쇼! 음악중심', 'k': 'live'}
        events = {'a': live, 'b': {**live, 'd': '2027-01-16'}, 'c': {**live, 'd': '2027-01-08', 'n': '뮤직뱅크', 't': '뮤직뱅크 본방'},
                  'f': {'d': '2027-01-23', 't': '팬미팅', 'c': 'fanmeeting'}}
        waiting = apply_notices(events, [{'d': '2027-01-07', 'show': '쇼! 음악중심'}, {'d': '2027-01-08', 'show': '뮤직뱅크'},
                                         {'d': '2027-01-23', 'sc': 1}, {'d': '2027-01-01', 'show': '인기가요'}])
        self.assertEqual((events['a']['s'], events['a']['sd']), (1, '2027-01-07'))
        self.assertNotIn('s', events['b'])
        self.assertEqual((events['c']['s'], 'sd' in events['c']), (1, False))
        self.assertTrue(events['f']['sc'])
        self.assertEqual(waiting, [{'d': '2027-01-01', 'show': '인기가요'}])

    def test_missing_future_gallery_events_are_reported(self):
        event = {'d': '2027-01-23', 't': '팬미팅', 'c': 'fanmeeting', 'source': 'gallery'}
        before = {'a': event, 'past': {**event, 'd': '2026-01-01'}, 'cal': {**event, 'source': None}}
        self.assertEqual(missing_future(before, {}, '2026-12-31'), [event])
        self.assertEqual(missing_future(before, {'a': event}, '2026-12-31'), [])

    def test_recent_drive_check_is_not_marked_failed_when_gallery_is_blocked(self):
        def status(hours):
            previous = {**POST, 'status': 'ok', 'foundIn': gallery.DRIVE,
                        'checkedAt': (NOW - gallery.timedelta(hours=hours)).isoformat()}
            with patch.object(gallery, 'find_latest', side_effect=gallery.GalleryError('403')):
                return gallery.sync_gallery({}, {}, previous, NOW, classify=classify)['status']
        self.assertEqual((status(5), status(48)), ('ok', 'failed'))

    def test_existing_calendar_id_preserved_and_musical_not_duplicated(self):
        existing = {'calendar-id': {'d': '2026-10-09', 't': '뮤지컬 헬스키친 공연 지원', 'c': 'musical'}}
        gallery.merge_events(existing, gallery.offline_events(POST, '2026-10-07', classify), {})
        self.assertEqual(len(existing), 7)
        self.assertEqual(existing['calendar-id']['time'], '14:00')

    def test_gallery_id_preserved_when_calendar_catches_up(self):
        old = gallery.offline_events(POST, '2026-10-07', classify)
        key, event = next((k, e) for k, e in old.items() if 'TAIPEI' in e['t'])
        existing = {'new-calendar-id': {**event, 't': 'ASIA TOUR [TOMORROW GLOW.] IN TAIPEI', 'source': 'calendar'}}
        gallery.merge_events(existing, {key: event}, old)
        self.assertEqual(list(existing), [key])
        self.assertEqual(existing[key]['source'], 'gallery')
        self.assertIs(existing[key]['sc'], False)

    def test_calendar_title_without_in_merges_and_keeps_alias(self):
        old = gallery.offline_events(POST, '2026-10-07', classify)
        key = next(k for k, e in old.items() if 'TOKYO 1일차' in e['t'])
        calendar = {'d': '2026-11-14', 't': gallery.with_city_in('ASIA TOUR [TOMORROW GLOW.] TOKYO 1일차'), 'c': 'concert'}
        self.assertEqual(calendar['t'], gallery.with_city_in(calendar['t']))
        # 이미 두 개로 저장된 상태에서 시작해도 하나로 합쳐지고, 다음 동기화에도 alias가 남는다.
        before = {**old, 'cal': calendar}
        for _ in range(2):
            events = {'cal': dict(calendar)}
            with patch.object(gallery, 'find_latest', side_effect=gallery.GalleryError('접근 실패')):
                gallery.sync_gallery(events, before, POST, datetime(2026, 12, 31, 9, tzinfo=gallery.KST), classify=classify)
            self.assertNotIn('cal', events)
            self.assertEqual(sum(e['d'] == '2026-11-14' for e in events.values()), 1)
            self.assertEqual(events[key]['alias'], ['cal'])
            before = events

    def test_kbs_and_kbs2_are_the_same_event(self):
        a = {'d': '2026-12-18', 't': 'KBS 가요대축제', 'c': 'music'}
        self.assertEqual(gallery.identity(a), gallery.identity({**a, 't': 'KBS2 가요대축제'}))

    def test_festival_related_videos_are_not_offline_events(self):
        self.assertIsNone(classify('Vitamin ME 가요대축제 댄스브레이크'))
        self.assertIsNone(classify('가요대축제 2차 라인업'))

    def test_yearend_shows_count_as_music_with_prerecording(self):
        for title in ('KBS 가요대축제', 'MBC 가요대제전', 'SBS 가요대전'):
            self.assertEqual(classify(title), 'music')
        events = {'new': {'d': '2026-12-18', 't': 'KBS 가요대축제', 'c': 'music'},
                  'old': {'d': '2025-12-19', 't': '2025 가요대축제', 'c': 'music'}}
        before = gallery.identity(events['new'])
        for _ in range(2):  # 다시 동기화해도 ' 본방'이 겹쳐 붙지 않는다
            mark_yearend(events)
        self.assertEqual(events['new']['t'], 'KBS 가요대축제 본방')
        self.assertEqual(events['new']['s'], 1)
        self.assertNotIn('s', events['old'])
        self.assertEqual(gallery.identity(events['new']), before)

    def test_failure_preserves_snapshot_and_success_removes_omitted_future_only(self):
        old = gallery.offline_events(POST, '2026-10-07', classify)
        old['past'] = {'d': '2026-10-01', 't': '지난 축제', 'c': 'campus', 'source': 'gallery'}
        current = {}
        with patch.object(gallery, 'find_latest', side_effect=gallery.GalleryError('접근 실패')):
            meta = gallery.sync_gallery(current, old, POST, NOW, classify=classify)
        self.assertEqual(current, old)
        self.assertEqual(meta['status'], 'failed')
        current = {}
        with patch.object(gallery, 'find_latest', return_value={**POST, 'schedule': '10/9 금 14시 [뮤지컬 헬스키친] : 지원'}):
            meta = gallery.sync_gallery(current, old, POST, NOW, classify=classify)
        self.assertEqual(len(current), 2)
        self.assertIn('past', current)
        self.assertEqual(meta['status'], 'ok')

    def test_older_search_snapshot_cannot_replace_last_verified_post(self):
        old = gallery.offline_events(POST, '2026-10-07', classify)
        current = {}
        with patch.object(gallery, 'find_latest', return_value={**POST, 'postedAt': '2026-10-01T00:07:31+09:00'}):
            meta = gallery.sync_gallery(current, old, POST, NOW, classify=classify)
        self.assertEqual(current, old)
        self.assertEqual(meta['status'], 'failed')

    def test_past_gallery_event_merges_when_video_calendar_catches_up(self):
        event = {'d': '2026-10-01', 't': '아주대학교 축제', 'c': 'campus',
                 'source': 'gallery', 'gu': POST['url']}
        current = {'new-calendar-id': {'d': '2026-10-01', 't': '아주대학교 축제', 'c': 'campus'}}
        with patch.object(gallery, 'find_latest', return_value=POST):
            gallery.sync_gallery(current, {'original-id': event}, POST, NOW, classify=classify)
        self.assertIn('original-id', current)
        self.assertNotIn('new-calendar-id', current)
        self.assertEqual(sum(e['d'] == '2026-10-01' for e in current.values()), 1)

    def test_night_post_counts_for_following_morning(self):
        html = post_html().replace('2026.10.06 00:07:31', '2026.10.05 23:30:00')
        post = gallery.read_post({'number': 1}, lambda _: html)
        self.assertEqual(post['morningDate'], '2026-10-06')


if __name__ == '__main__':
    unittest.main()
