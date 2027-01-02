#!/usr/bin/env python3
"""Synthetic timesheet tests. Run directly with Python 3.9 or newer."""
import contextlib
import csv
import io
import json
import os
import sys
from datetime import date, datetime, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from test_digest import REPO, load

t = load('timesheet', os.path.join(REPO, 'skills', 'timesheet', 'timesheet.py'))
DAY = date(2026, 6, 1)


def event(stamp, project='Web', ident=None):
    return {'ts': int(datetime.fromisoformat(stamp).timestamp() * 1000), 'project': project,
            '_id': ident or stamp + project, 'sessionId': 'synthetic', 'message': 'Build a page.'}


def estimate(rows, **kw):
    return t.estimate(rows, {}, DAY, date(2026, 6, 7), timezone.utc, **kw)


def test_single_block_and_rounding():
    rows = [event('2026-06-01T10:00:00+00:00'), event('2026-06-01T10:20:00+00:00')]
    got = estimate(rows)
    assert got['estimated_total_hours'] == .5 and got['interval_count'] == 2
    assert estimate(rows, rounding=1)['total_minutes_by_day']['2026-06-01'] == 25
    assert got['projects'][0]['unrounded_minutes_by_day']['2026-06-01'] == 25


def test_idle_gap_and_project_switches():
    rows = [event('2026-06-01T10:00:00+00:00'), event('2026-06-01T11:00:00+00:00')]
    assert estimate(rows, rounding=1)['total_minutes_by_day']['2026-06-01'] == 10
    rows = [event('2026-06-01T10:00:00+00:00', 'A'), event('2026-06-01T10:20:00+00:00', 'B')]
    got = estimate(rows, rounding=1)
    assert [p['minutes_by_day']['2026-06-01'] for p in got['projects']] == [5, 20]


def test_midnight_clipping_and_duplicates():
    rows = [event('2026-06-01T23:55:00+00:00'), event('2026-06-02T00:10:00+00:00')]
    got = estimate(rows + rows, rounding=1)
    assert got['event_count'] == 2
    assert list(got['total_minutes_by_day'].values())[:2] == [10, 10]
    assert estimate([event('2026-06-01T00:02:00+00:00')], rounding=1)['estimated_total_hours'] == round(2/60, 4)
    assert estimate([event('2026-06-08T00:00:00+00:00')])['event_count'] == 0


def test_dst_elapsed_time():
    try:
        zone = ZoneInfo('America/New_York')
    except ZoneInfoNotFoundError:
        print('SKIP DST: timezone database unavailable')
        return
    for day, first, last in [('2026-03-08','2026-03-08T01:50:00-05:00','2026-03-08T03:10:00-04:00'),
                              ('2026-11-01','2026-11-01T01:50:00-04:00','2026-11-01T01:10:00-05:00')]:
        d = date.fromisoformat(day)
        got = t.estimate([event(first), event(last)], {}, d, d, zone, rounding=1)
        assert got['total_minutes_by_day'][day] == 25, got


def test_labels_probes_and_empty_week():
    row = event('2026-06-01T10:00:00+00:00', 'raw')
    got = t.estimate([row], {'mappings': {'raw': 'Café'}}, DAY, DAY, timezone.utc)
    assert got['projects'][0]['project'] == 'Café'
    row.update(sessionId='install-verify', project='pulse-install')
    assert estimate([row])['event_count'] == 0
    empty = estimate([])
    assert empty['estimated_total_hours'] == 0 and len(empty['dates']) == 7


def test_projects_that_differ_only_by_case_share_a_row():
    rows = [event('2026-06-01T10:00:00+00:00', 'Client API'), event('2026-06-01T10:20:00+00:00', 'client api')]
    got = estimate(rows, rounding=1)
    assert [(p['project'], p['minutes_by_day']['2026-06-01']) for p in got['projects']] == [('Client API', 25)], got


def test_period_and_invalid_input():
    with patch.object(t, 'resolve_week_end', return_value=date(2026, 6, 7)) as resolve:
        assert t.period(None, None, timezone.utc) == (DAY, date(2026, 6, 7))
        resolve.assert_called_once_with(None, timezone.utc)
    assert t.period('2024-01-01', '2024-12-31', timezone.utc) == (date(2024, 1, 1), date(2024, 12, 31))
    for args in [('2026-06-01',None), ('bad','2026-06-02'), ('2026-06-02','2026-06-01')]:
        try:
            t.period(*args, tz=timezone.utc)
            assert False, args
        except ValueError:
            pass
    for kw in [{'idle_gap':0}, {'rounding':0}, {'lead_in':-1}, {'lead_in':31}]:
        try:
            estimate([], **kw)
            assert False, kw
        except ValueError:
            pass
    for stamp in [None, True, float('nan'), float('inf'), '123']:
        try:
            estimate([{'ts':stamp}])
            assert False, stamp
        except ValueError:
            pass


def test_chunked_http_and_malformed_response():
    calls = []
    class Response(io.BytesIO):
        pass
    def opener(req, timeout):
        calls.append(parse_qs(urlparse(req.full_url).query))
        assert req.get_header('Authorization') == 'Bearer synthetic'
        return Response(b'{"rows": []}')
    with patch.object(t, 'urlopen', opener):
        assert t.fetch_events('https://example.invalid', 'synthetic', 0, t.MAX_RANGE_MS * 2 + 1) == []
    assert len(calls) == 3
    assert calls[1]['startTs'] == calls[0]['endTs']
    assert calls[2]['endTs'] == [str(t.MAX_RANGE_MS * 2 + 1)]
    with patch.object(t, 'urlopen', lambda *a, **kw: Response(b'{"error":"bad"}')):
        try:
            t.fetch_events('https://example.invalid', 'synthetic', 0, 1)
            assert False
        except ValueError:
            pass


def test_formats_and_cli_refusal_before_network():
    data = estimate([event('2026-06-01T10:00:00+00:00', '=SUM(A1)')], rounding=1)
    assert json.loads(t.render(data, 'json'))['estimated'] is True
    assert 'Estimated hours' in t.render(data, 'markdown')
    rows = list(csv.reader(io.StringIO(t.render(data, 'csv'))))
    assert rows[1][0].startswith("'=") and 'estimated' in rows[0][0]
    with patch.object(t, 'utf8_stdio'), patch.object(t, 'load_config', return_value={}), \
         patch.object(t, 'fetch_events', side_effect=AssertionError('network called')), \
         patch.object(sys, 'argv', ['timesheet', '--rounding', '0']), \
         contextlib.redirect_stderr(io.StringIO()) as err:
        assert t.main() == 2 and 'rounding' in json.loads(err.getvalue())['error']


def test_interleaved_projects_and_zero_rounding():
    rows = [event('2026-06-01T10:00:00+00:00', 'A'),
            event('2026-06-01T10:01:00+00:00', 'B'),
            event('2026-06-01T10:02:00+00:00', 'A')]
    got = estimate(rows)
    assert [p['unrounded_minutes_by_day']['2026-06-01'] for p in got['projects']] == [6, 1]
    assert got['estimated_total_hours'] == 0
    assert len(list(csv.reader(io.StringIO(t.render(got, 'csv'))))) == 2


def test_range_start_uses_previous_turn_without_counting_it():
    rows = [event('2026-06-15T23:40:00+00:00', 'Previous'),
            event('2026-06-16T00:10:00+00:00', 'Current')]
    day = date(2026, 6, 16)
    narrow = t.estimate(rows, {}, day, day, timezone.utc, rounding=1)
    wide = t.estimate(rows, {}, date(2026, 6, 15), day, timezone.utc, rounding=1)
    assert narrow['total_minutes_by_day']['2026-06-16'] == 10
    assert narrow['total_minutes_by_day']['2026-06-16'] == wide['total_minutes_by_day']['2026-06-16']
    assert narrow['event_count'] == narrow['interval_count'] == 1
    assert [p['project'] for p in narrow['projects']] == ['Current']


def test_a_day_is_the_same_in_any_range():
    rows = [event('2026-06-15T23:40:00+00:00'), event('2026-06-16T00:10:00+00:00'),
            event('2026-06-16T23:58:00+00:00'), event('2026-06-17T00:20:00+00:00')]
    days = [date(2026, 6, 15), date(2026, 6, 16), date(2026, 6, 17)]
    wide = t.estimate(rows, {}, days[0], days[-1], timezone.utc, rounding=1)
    assert list(wide['total_minutes_by_day'].values()) == [25, 17, 20]
    for day in days:
        alone = t.estimate(rows, {}, day, day, timezone.utc, rounding=1)
        assert alone['total_minutes_by_day'] == {day.isoformat(): wide['total_minutes_by_day'][day.isoformat()]}
    first = t.estimate(rows, {}, days[0], days[0], timezone.utc, rounding=1)
    assert first['event_count'] == 1 and first['interval_count'] == 2
    lead_in_only = t.estimate([event('2026-06-16T00:02:00+00:00')], {}, days[0], days[0], timezone.utc, rounding=1)
    assert lead_in_only['total_minutes_by_day'] == {'2026-06-15': 3} and lead_in_only['event_count'] == 0


def test_oversized_range_refused_before_network():
    with patch.object(t, 'utf8_stdio'), patch.object(t, 'load_config', return_value={}), \
         patch.object(t, 'fetch_events', side_effect=AssertionError('network called')), \
         patch.object(sys, 'argv', ['timesheet', '--since', '2020-01-01', '--until', '2026-11-22']), \
         contextlib.redirect_stderr(io.StringIO()) as err:
        assert t.main() == 2
        assert '366' in json.loads(err.getvalue())['error']


def test_cli_fetches_lookback_and_reports_errors():
    from urllib.error import URLError
    for failure, expected in [(URLError('offline'), 'offline'), (TimeoutError('timed out'), 'timed out'),
                              (OSError('unreachable'), 'unreachable'), (ValueError('bad rows'), 'bad rows')]:
        with patch.object(t, 'utf8_stdio'), patch.object(t, 'load_config', return_value={}), \
             patch.object(t, 'convex_creds', return_value=('https://example.invalid', 'synthetic', None)), \
             patch.object(t, 'load_labels', return_value={}), \
             patch.object(t, 'get_tz', return_value=timezone.utc), \
             patch.object(t, 'fetch_events', side_effect=failure) as fetch, \
             patch.object(sys, 'argv', ['timesheet', '--since', '2026-06-16', '--until', '2026-06-16']), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            assert t.main() == 1
            assert expected in json.loads(err.getvalue())['error']
            begin, end = t.bounds(date(2026, 6, 16), date(2026, 6, 16), timezone.utc)
            assert fetch.call_args.args[2:] == (begin - 30 * 60000, end + 30 * 60000)


def test_cli_explains_refused_token_and_preserves_other_http_errors():
    from urllib.error import HTTPError
    token = 'synthetic-' + 'private-token'
    for status in (401, 403, 500):
        failure = HTTPError('https://example.invalid/' + token, status, token, {}, None)
        with patch.object(t, 'utf8_stdio'), patch.object(t, 'load_config', return_value={}), \
                patch.object(t, 'convex_creds', return_value=('https://example.invalid', token, None)), \
                patch.object(t, 'load_labels', return_value={}), \
                patch.object(t, 'get_tz', return_value=timezone.utc), \
                patch.object(t, 'fetch_events', side_effect=failure), \
                patch.object(sys, 'argv', ['timesheet', '--since', '2026-06-16', '--until', '2026-06-16']), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            assert t.main() == 1
        message = json.loads(err.getvalue())['error']
        if status == 401:
            assert 'backend does not accept' in message
            assert 'python3 skills/setup/install.py' in message
            assert token not in err.getvalue()
            assert message == 'fetch failed: ' + sys.modules['common'].convex_auth_hint(401)
        else:
            assert message == f'fetch failed: HTTP {status}'


def main():
    tests = [v for k,v in sorted(globals().items()) if k.startswith('test_')]
    for fn in tests:
        fn()
        print('OK', fn.__name__)
    print(f'\n{len(tests)} passed')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
