"""Tests for scripts/watch_live_matches.py"""
import contextlib
from datetime import date, datetime, timedelta
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

import pandas as pd
import pytz
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))

import watch_live_matches as wlm  # noqa: E402
from watch_live_matches import (  # noqa: E402
    LEAD_IN,
    RUN_OUT,
    all_settled,
    has_started_unfinished,
    is_live,
    match_window,
    stop_reason,
    trigger_pages_deploy,
)

JST = pytz.timezone('Asia/Tokyo')
TODAY = date(2026, 8, 29)


def _matches(*rows) -> pd.DataFrame:
    """Build a match frame from (start_time, status) pairs."""
    return pd.DataFrame([{'start_time': s, 'status': st} for (s, st) in rows])


def _at(hour, minute=0) -> datetime:
    return JST.localize(datetime(2026, 8, 29, hour, minute))


class TestMatchWindow(unittest.TestCase):
    """Test for match_window function"""

    def test_no_matches_today(self):
        self.assertIsNone(match_window(pd.DataFrame(), TODAY, _at(12), tzinfo=JST))

    def test_window_spans_first_to_last_kickoff(self):
        frame = _matches(('18:00', 'ＶＳ'), ('19:00', 'ＶＳ'))

        start, end = match_window(frame, TODAY, _at(12), tzinfo=JST)

        self.assertEqual(start.strftime('%H:%M'),
                         (datetime(2026, 8, 29, 18, 0) - LEAD_IN).strftime('%H:%M'))
        self.assertEqual(end.strftime('%H:%M'),
                         (datetime(2026, 8, 29, 19, 0) + RUN_OUT).strftime('%H:%M'))

    def test_undecided_kickoff_is_ignored(self):
        """A blank time must not drag the window back to midnight."""
        frame = _matches(('', 'ＶＳ'), ('19:00', 'ＶＳ'))

        start, _ = match_window(frame, TODAY, _at(12), tzinfo=JST)

        self.assertEqual(start.strftime('%H:%M'), '18:55')

    def test_only_undecided_kickoffs_gives_no_window(self):
        self.assertIsNone(match_window(_matches(('', 'ＶＳ')), TODAY, _at(12), tzinfo=JST))

    def test_live_match_anchors_the_window_on_now(self):
        """A match under way has no kick-off time left on the page."""
        frame = _matches(('', '速報中前半 30分'))

        start, end = match_window(frame, TODAY, _at(19, 30), tzinfo=JST)

        self.assertEqual(start, _at(19, 30) - LEAD_IN)
        self.assertEqual(end, _at(19, 30) + RUN_OUT)

    def test_live_match_extends_a_window_built_from_kickoffs(self):
        frame = _matches(('', '速報中後半 10分'), ('19:00', 'ＶＳ'))

        _, end = match_window(frame, TODAY, _at(21, 0), tzinfo=JST)

        self.assertEqual(end, _at(21, 0) + RUN_OUT)


class TestAllSettled(unittest.TestCase):
    """Test for all_settled function"""

    def test_empty_is_settled(self):
        self.assertTrue(all_settled(pd.DataFrame()))

    def test_finished_and_cancelled_are_settled(self):
        self.assertTrue(all_settled(_matches(('18:00', '試合終了'), ('19:00', '試合中止'))))

    def test_scheduled_match_is_not_settled(self):
        self.assertFalse(all_settled(_matches(('18:00', '試合終了'), ('19:00', 'ＶＳ'))))

    def test_live_match_is_not_settled(self):
        self.assertFalse(all_settled(_matches(('', '速報中前半 30分'))))


class TestIsLive(unittest.TestCase):
    """Test for is_live function"""

    def test_detects_the_live_marker(self):
        self.assertTrue(is_live(_matches(('', '速報中後半 5分'))))

    def test_no_live_marker(self):
        self.assertFalse(is_live(_matches(('18:00', '試合終了'), ('19:00', 'ＶＳ'))))

    def test_empty_frame(self):
        self.assertFalse(is_live(pd.DataFrame()))


class TestHasStartedUnfinished(unittest.TestCase):
    """Tells a genuine stall apart from the ordinary wait between fixtures."""

    def _check(self, matches, hour, minute=0):
        return has_started_unfinished(matches, TODAY, _at(hour, minute), tzinfo=JST)

    def test_a_live_match_counts(self):
        self.assertTrue(self._check(_matches(('18:00', '速報中後半 20分')), 19))

    def test_a_kicked_off_match_counts_even_without_the_live_marker(self):
        """The source can stall before it ever marks the match live."""
        self.assertTrue(self._check(_matches(('18:00', 'ＶＳ')), 19))

    def test_an_upcoming_match_does_not_count(self):
        """Waiting for the evening kick-off is not a stall."""
        self.assertFalse(self._check(_matches(('19:30', 'ＶＳ')), 16))

    def test_settled_matches_do_not_count(self):
        self.assertFalse(self._check(_matches(('18:00', '試合終了'),
                                              ('18:00', '試合中止')), 21))

    def test_an_undecided_kick_off_does_not_count(self):
        """A blank time says nothing about whether the match has started."""
        self.assertFalse(self._check(_matches(('未定', 'ＶＳ')), 21))

    def test_the_gap_between_two_fixtures_is_not_a_stall(self):
        """14:00 finished, 19:30 still to come -- nothing is under way at 16:00."""
        self.assertFalse(self._check(_matches(('14:00', '試合終了'),
                                              ('19:30', 'ＶＳ')), 16))


class TestStopReason(unittest.TestCase):
    """What ends the watch, now that the window's end no longer does."""

    LIVE = _matches(('18:00', '速報中後半 20分'))
    DONE = _matches(('18:00', '試合終了'))

    def test_every_match_final_stops_the_watch(self):
        self.assertIsNotNone(stop_reason(self.DONE, stale_polls=0, max_stale=12))

    def test_a_live_match_keeps_the_watch_going(self):
        self.assertIsNone(stop_reason(self.LIVE, stale_polls=0, max_stale=12))

    def test_a_stalled_source_gives_up(self):
        """An unexpected record must not hold the job open to its budget."""
        reason = stop_reason(self.LIVE, stale_polls=12, max_stale=12)
        self.assertIsNotNone(reason)
        self.assertIn('not moving', reason)

    def test_a_stall_short_of_the_limit_keeps_going(self):
        self.assertIsNone(stop_reason(self.LIVE, stale_polls=11, max_stale=12))


def _completed(returncode: int, stderr: str = '') -> subprocess.CompletedProcess:
    """Build a finished process for the deploy dispatch to inspect."""
    return subprocess.CompletedProcess(args=[], returncode=returncode,
                                       stdout='', stderr=stderr)


class TestPagesDeploy(unittest.TestCase):
    """A push made with GITHUB_TOKEN does not start a workflow of its own."""

    def test_dispatches_the_deploy_workflow(self):
        with mock.patch.object(wlm, 'run', return_value=_completed(0)) as run:
            self.assertTrue(trigger_pages_deploy())
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         ['gh', 'workflow', 'run', 'deploy-pages.yaml'])

    def test_a_failed_dispatch_does_not_end_the_watch(self):
        """The next poll pushes the same data and dispatches again."""
        with mock.patch.object(wlm, 'run', return_value=_completed(1, 'boom')):
            self.assertFalse(trigger_pages_deploy())


class TestReaderWarningsAreForwarded(unittest.TestCase):
    """A poll that succeeds can still have something to report (#317).

    poll_once() used to log only 'Reader finished', so the reader's own warnings
    never reached the job log and a growing CSV went unnoticed for a whole watch.
    """

    READER_LOG = (
        "07:06:44 [INFO] read_jleague_matches: Reading match file J1.csv\n"
        "07:06:45 [WARNING] read_jleague_matches: Dropped 1 J1 card(s) naming no teams\n"
        "07:06:46 [INFO] read_jleague_matches: Done\n"
    )

    def test_only_the_warnings_are_picked_out(self):
        self.assertEqual(
            wlm.reader_warnings(self.READER_LOG),
            ["07:06:45 [WARNING] read_jleague_matches: "
             "Dropped 1 J1 card(s) naming no teams"])

    def test_a_quiet_reader_adds_nothing(self):
        self.assertEqual(wlm.reader_warnings("07:06:44 [INFO] all good\n"), [])

    def test_poll_logs_the_warning(self):
        with mock.patch.object(wlm, 'run',
                               return_value=_completed(0, self.READER_LOG)):
            with self.assertLogs(wlm.logger, level='WARNING') as logged:
                wlm.poll_once()

        self.assertIn('naming no teams', '\n'.join(logged.output))

    def test_a_failed_poll_still_reports_the_failure(self):
        with mock.patch.object(wlm, 'run', return_value=_completed(1, 'boom')):
            with self.assertLogs(wlm.logger, level='ERROR') as logged:
                wlm.poll_once()

        self.assertIn('boom', '\n'.join(logged.output))


class _StopLoop(Exception):
    """Raised from the patched sleep to end the watch loop under test."""


class TestWatchDayIsFixed(unittest.TestCase):
    """The loop must re-read the day it started on, not whatever day it is now.

    Re-reading the current date emptied the frame at midnight, and an empty
    frame reads as "everything has finished" -- so a match still being played
    was abandoned the moment the date rolled (#311).
    """

    def test_the_watch_survives_midnight(self):
        """Reaching sleep means the loop went round again past midnight.

        Before the fix the loop reloaded 09/07, got nothing, and returned 0
        without ever sleeping.
        """
        before = JST.localize(datetime(2026, 9, 6, 23, 50))
        after = JST.localize(datetime(2026, 9, 7, 0, 5))
        live = _matches(('18:00', '速報中後半 20分'))

        class _Clock(datetime):
            """A clock that steps past midnight between the two now() calls."""

            _times = iter([before, after])

            @classmethod
            def now(cls, tz=None):
                # Never run dry: the loop must fail on the day it reads, not on
                # how many times it looks at the clock.
                return next(cls._times, after)

        def _load(day):
            return live if day == before.date() else pd.DataFrame()

        window = (before - timedelta(hours=1), before + timedelta(hours=2))

        with mock.patch.object(wlm, 'datetime', _Clock), \
                mock.patch.object(wlm, 'load_todays_matches', side_effect=_load), \
                mock.patch.object(wlm, 'match_window', return_value=window), \
                mock.patch.object(wlm, 'poll_once'), \
                mock.patch.object(wlm.time, 'sleep', side_effect=_StopLoop), \
                mock.patch.object(sys, 'argv', ['watch', '--no-push']):
            with self.assertRaises(_StopLoop):
                wlm.main()


class TestWatchDateFollowsTheData(unittest.TestCase):
    """The day to watch comes from the CSVs, not from when the run started (#315).

    GitHub starts scheduled runs hours late, so the evening slot routinely lands
    past midnight.  Taking the clock's date there looked for the new day's
    fixtures, found none and quit with the evening's matches still unsettled.
    """

    NOW = JST.localize(datetime(2026, 9, 7, 0, 30))
    YESTERDAY = date(2026, 9, 6)

    def _resolve(self, yesterday_matches):
        def _load(day):
            return yesterday_matches if day == self.YESTERDAY else pd.DataFrame()

        with mock.patch.object(wlm, 'load_todays_matches', side_effect=_load):
            return wlm.resolve_watch_date(self.NOW)

    def test_a_live_match_from_yesterday_keeps_that_day(self):
        self.assertEqual(self._resolve(_matches(('19:00', '速報中後半 50分'))),
                         self.YESTERDAY)

    def test_an_overdue_match_from_yesterday_keeps_that_day(self):
        """Kicked off but never marked live is still unfinished business."""
        self.assertEqual(self._resolve(_matches(('21:00', 'ＶＳ'))), self.YESTERDAY)

    def test_a_settled_yesterday_hands_over_to_today(self):
        self.assertEqual(self._resolve(_matches(('19:00', '試合終了'))),
                         self.NOW.date())

    def test_a_yesterday_without_matches_hands_over_to_today(self):
        self.assertEqual(self._resolve(pd.DataFrame()), self.NOW.date())

    def test_todays_match_window_takes_priority_over_a_stale_yesterday(self):
        now = JST.localize(datetime(2026, 10, 3, 14, 22))
        frames = {date(2026, 10, 2): _matches(('19:00', 'ＶＳ')),
                  now.date(): _matches(('14:00', '速報中前半 22分'), ('17:00', 'ＶＳ'))}
        with mock.patch.object(wlm, 'load_todays_matches',
                               side_effect=lambda day: frames[day]):
            self.assertEqual(wlm.resolve_watch_date(now), now.date())

    def test_tonights_fixture_does_not_abandon_yesterdays_live_match(self):
        frames = {self.YESTERDAY: _matches(('19:00', '速報中後半 50分')),
                  self.NOW.date(): _matches(('19:00', 'ＶＳ'))}
        with mock.patch.object(wlm, 'load_todays_matches',
                               side_effect=lambda day: frames[day]):
            self.assertEqual(wlm.resolve_watch_date(self.NOW), self.YESTERDAY)

    def test_a_run_landing_past_midnight_still_watches_the_evening(self):
        """Reaching sleep means the run found yesterday's match and started polling.

        Before the fix it read the new day, found no fixture and returned 0.
        """
        now = self.NOW
        live = _matches(('19:00', '速報中後半 50分'))

        class _Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        def _load(day):
            return live if day == self.YESTERDAY else pd.DataFrame()

        window = (now - timedelta(hours=1), now + timedelta(hours=2))

        with mock.patch.object(wlm, 'datetime', _Clock), \
                mock.patch.object(wlm, 'load_todays_matches', side_effect=_load), \
                mock.patch.object(wlm, 'match_window', return_value=window), \
                mock.patch.object(wlm, 'poll_once'), \
                mock.patch.object(wlm.time, 'sleep', side_effect=_StopLoop), \
                mock.patch.object(sys, 'argv', ['watch', '--no-push']):
            with self.assertRaises(_StopLoop):
                wlm.main()


class TestStallIsJudgedOnMatchData(unittest.TestCase):
    """A stall is today's matches not moving, not a clean working tree.

    The reader rewrites csv_timestamp.csv on every fetch, so each poll found
    something to push and the count was reset every time: a match stuck on its
    live status held the job open to its budget, pushing and deploying every
    five minutes (#313).
    """

    NOW = JST.localize(datetime(2026, 9, 9, 20, 30))
    MAX_STALE = 3
    SLEEPS = 10

    def _watch(self, reads, pushed):
        """Run the loop until it stops on its own or has slept SLEEPS times.

        Args:
            reads (list[pd.DataFrame]): What each read of today's matches returns,
                starting with the read made before the loop; the last one repeats.
            pushed (bool): What every commit_and_push() reports.

        Returns:
            tuple[int | None, int, str]: Exit code (None if the loop had to be cut
            off), how many times it slept, and what it printed.
        """
        now = self.NOW

        class _Clock(datetime):
            """A clock that stands still, so the job budget never runs out."""

            @classmethod
            def now(cls, tz=None):
                return now

        frames = iter(reads)
        sleep = mock.Mock(side_effect=[None] * self.SLEEPS + [_StopLoop()])
        window = (now - timedelta(hours=1), now + timedelta(hours=2))
        argv = ['watch', '--no-deploy', '--max-stale-polls', str(self.MAX_STALE)]
        out = io.StringIO()

        with mock.patch.object(wlm, 'datetime', _Clock), \
                mock.patch.object(wlm, 'load_todays_matches',
                                  side_effect=lambda day: next(frames, reads[-1])
                                  if day == now.date() else pd.DataFrame()), \
                mock.patch.object(wlm, 'match_window', return_value=window), \
                mock.patch.object(wlm, 'poll_once'), \
                mock.patch.object(wlm, 'commit_and_push', return_value=pushed), \
                mock.patch.object(wlm.time, 'sleep', sleep), \
                mock.patch.object(sys, 'argv', argv), \
                contextlib.redirect_stdout(out):
            try:
                code = wlm.main()
            except _StopLoop:
                code = None
        return code, sleep.call_count, out.getvalue()

    def test_timestamp_only_polls_count_towards_a_stall(self):
        """Every push succeeds, yet the live match never moves: give up and say so."""
        stuck = _matches(('19:00', '速報中後半 49分'))

        code, sleeps, out = self._watch([stuck], pushed=True)

        self.assertIsNotNone(code, "kept polling a match that never moved, because "
                                   "each poll had a timestamp to push")
        self.assertEqual(sleeps, self.MAX_STALE - 1)
        self.assertIn('::warning::', out)

    def test_a_moving_match_is_not_a_stall_even_when_the_push_fails(self):
        """A lost push says nothing about the source; the next poll carries the data."""
        moving = [_matches(('19:00', f'速報中後半 {minute}分')) for minute in range(0, 60, 4)]

        code, _, _ = self._watch(moving, pushed=False)

        self.assertIsNone(code, "gave up on a match that was still moving")

    def test_the_count_restarts_when_the_match_moves(self):
        """Half time holds the status for a few polls; the second half resets the count."""
        half_time = _matches(('19:00', '速報中前半終了'))
        second_half = _matches(('19:00', '速報中後半 0分'))

        code, sleeps, _ = self._watch([half_time, half_time, half_time, second_half],
                                      pushed=True)

        # Two quiet polls, one that moves, then three quiet ones to give up.
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, 5)

    def test_every_match_final_stops_without_a_warning(self):
        live = _matches(('19:00', '速報中後半 45分'))
        done = _matches(('19:00', '試合終了'))

        code, sleeps, out = self._watch([live, done], pushed=True)

        self.assertEqual((code, sleeps), (0, 0))
        self.assertNotIn('::warning::', out)


class TestWatchHandsOverToUpcomingMatches(unittest.TestCase):
    """One unreported result must not cut off the next day's or evening's games."""

    def _watch(self, previous_day, initial_hour=None, initial_minute=0, max_stale=1,
               budget_minutes=360):
        hour = initial_hour if initial_hour is not None else (12 if previous_day else 15)
        now = JST.localize(datetime(2026, 10, 3, hour, initial_minute))
        day = now.date()
        yesterday = day - timedelta(days=1)
        stuck = _matches(('19:00' if previous_day else '14:00', 'ＶＳ'))
        fixtures = _matches(('17:00', 'ＶＳ'))
        frames = {yesterday: stuck if previous_day else pd.DataFrame(),
                  day: fixtures if previous_day else pd.concat([stuck, fixtures])}
        polls = []

        class _Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        def _sleep(seconds):
            nonlocal now
            now += timedelta(seconds=seconds)
            if len(polls) > 30:
                raise _StopLoop

        def _poll():
            polls.append(now)
            if now.hour >= 17:
                done = _matches(('17:00', '試合終了'))
                frames[day] = done if previous_day else pd.concat([stuck, done])

        argv = ['watch', '--no-push', '--budget-minutes', str(budget_minutes),
                '--max-stale-polls', str(max_stale)]
        out = io.StringIO()
        with mock.patch.object(wlm, 'datetime', _Clock), \
                mock.patch.object(wlm, 'load_todays_matches',
                                  side_effect=lambda d: frames.get(d, pd.DataFrame())), \
                mock.patch.object(wlm, 'poll_once', side_effect=_poll), \
                mock.patch.object(wlm.time, 'sleep', side_effect=_sleep), \
                mock.patch.object(sys, 'argv', argv), \
                contextlib.redirect_stdout(out):
            code = wlm.main()
        return code, polls, out.getvalue()

    def test_a_stalled_yesterday_hands_over_to_todays_kickoff(self):
        code, polls, _ = self._watch(previous_day=True)

        self.assertEqual(code, 0)
        self.assertTrue(any(p.hour >= 17 for p in polls),
                        'stopped on yesterday before polling the 17:00 match')

    def test_a_stalled_afternoon_result_does_not_abandon_the_evening(self):
        code, polls, _ = self._watch(previous_day=False)

        self.assertEqual(code, 0)
        self.assertTrue(any(p.hour >= 17 for p in polls),
                        'stopped on the missing 14:00 result before the 17:00 match')

    def test_an_opening_window_hands_over_before_the_stall_limit(self):
        code, polls, out = self._watch(previous_day=True, initial_hour=16,
                                      initial_minute=50, max_stale=12)

        self.assertEqual(code, 0)
        self.assertTrue(any(p.hour >= 17 for p in polls))
        self.assertNotIn('::warning::', out,
                         'kept watching yesterday after today reached kick-off')

    def test_a_kickoff_beyond_the_budget_is_left_for_a_later_run(self):
        code, polls, _ = self._watch(previous_day=True, budget_minutes=60)

        self.assertEqual(code, 0)
        self.assertEqual(len(polls), 1,
                         'waited past the job budget to reach the next kick-off')


class TestHandOn(unittest.TestCase):
    """A run that leaves a match behind must start its own successor (#373)."""

    def _main(self, now, frames, *extra, poll=None, returncode=0):
        """Run main() on a clock that only moves by sleeping."""
        polls, dispatched = [], []

        class _Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        def _sleep(seconds):
            nonlocal now
            now += timedelta(seconds=seconds)

        def _poll():
            polls.append(now)
            if poll:
                poll(now, frames)

        def _run(command, cwd=None):
            dispatched.append(command)
            return _completed(returncode, 'HTTP 403')

        out = io.StringIO()
        with mock.patch.object(wlm, 'datetime', _Clock), \
                mock.patch.object(wlm, 'load_todays_matches',
                                  side_effect=lambda d: frames.get(d, pd.DataFrame())), \
                mock.patch.object(wlm, 'poll_once', side_effect=_poll), \
                mock.patch.object(wlm, 'run', side_effect=_run), \
                mock.patch.object(wlm.time, 'sleep', side_effect=_sleep), \
                mock.patch.object(sys, 'argv', ['watch', '--no-push', *extra]), \
                contextlib.redirect_stdout(out):
            code = wlm.main()
        self.assertEqual(code, 0)
        return [c[3] for c in dispatched], dispatched, polls, out.getvalue()

    def test_an_evening_kickoff_just_past_the_budget_is_watched_by_the_next_run(self):
        """10/21: started 13:54, out of budget at 18:53, kick-off at 19:00."""
        def _poll(now, frames):
            if now.hour >= 15:
                frames[TODAY] = _matches(('13:00', '試合終了'), ('19:00', 'ＶＳ'))

        started, _, polls, _ = self._main(
            _at(13, 54), {TODAY: _matches(('13:00', 'ＶＳ'), ('19:00', 'ＶＳ'))},
            '--hand-on', poll=_poll)

        self.assertTrue(polls)
        self.assertEqual(started, [wlm.WATCH_WORKFLOW])

    def test_a_match_cut_off_by_the_budget_is_watched_by_the_next_run(self):
        def _poll(now, frames):
            frames[TODAY] = _matches(('18:30', f'{now:%H:%M}(速報中)'))

        started, _, _, _ = self._main(
            _at(18), {TODAY: _matches(('18:30', 'ＶＳ'))}, '--hand-on',
            '--budget-minutes', '60', poll=_poll)

        self.assertEqual(started, [wlm.WATCH_WORKFLOW])

    def test_a_kickoff_beyond_the_budget_goes_through_the_relay(self):
        """12/04: started 10:08 for an 18:30 kick-off and simply quit."""
        now = _at(10, 8)
        started, commands, polls, _ = self._main(
            now, {TODAY: _matches(('18:30', 'ＶＳ'))}, '--hand-on')

        self.assertEqual(polls, [])
        self.assertEqual(started, [wlm.RELAY_WORKFLOW])
        self.assertIn(f'requested_at={int(now.timestamp())}', commands[0])

    def test_tomorrows_matches_keep_the_chain_going(self):
        """12/13: no run started between midnight and the final whistle."""
        started, _, _, _ = self._main(
            _at(23, 51), {TODAY: _matches(('16:00', '試合終了')),
                          TODAY + timedelta(days=1): _matches(('13:00', 'ＶＳ'))},
            '--hand-on')

        self.assertEqual(started, [wlm.RELAY_WORKFLOW])

    def test_tomorrow_never_starts_the_watcher_directly(self):
        """That run would find nothing to watch and start the next at once."""
        started, _, _, _ = self._main(
            _at(23, 51), {TODAY + timedelta(days=1): _matches(('00:30', 'ＶＳ'))},
            '--hand-on')

        self.assertEqual(started, [wlm.RELAY_WORKFLOW])

    def test_the_chain_ends_when_nothing_is_coming_up(self):
        for frames in ({}, {TODAY: _matches(('16:00', '試合終了'))},
                       {TODAY + timedelta(days=1): _matches(('', 'ＶＳ'), ('未定', 'ＶＳ'))}):
            with self.subTest(frames=frames):
                self.assertEqual(self._main(_at(20), frames, '--hand-on')[0], [])

    def test_a_stalled_result_does_not_restart_the_watch(self):
        """Giving up on a silent source must not be undone by a successor."""
        started, _, polls, out = self._main(
            _at(15), {TODAY: _matches(('14:00', 'ＶＳ'))}, '--hand-on',
            '--max-stale-polls', '2')

        self.assertEqual(len(polls), 2)
        self.assertIn('stalled', out)
        self.assertEqual(started, [])

    def test_local_and_dry_runs_start_nothing(self):
        frames = {TODAY: _matches(('18:30', 'ＶＳ'))}
        self.assertEqual(self._main(_at(10), frames)[0], [])
        self.assertEqual(self._main(_at(10), frames, '--hand-on', '--dry-run')[0], [])

    def test_a_failed_dispatch_is_shown_but_does_not_fail_the_job(self):
        _, _, _, out = self._main(
            _at(10), {TODAY: _matches(('18:30', 'ＶＳ'))}, '--hand-on', returncode=1)

        self.assertIn('::warning::Could not hand the live watch on', out)


class TestRelayWorkflow(unittest.TestCase):
    """The hold is a repository setting, so losing it must stop the chain."""

    WORKFLOWS = Path(__file__).resolve().parent.parent / '.github' / 'workflows'

    def setUp(self):
        text = (self.WORKFLOWS / wlm.RELAY_WORKFLOW).read_text(encoding='utf-8')
        self.job = yaml.safe_load(text)['jobs']['relay']

    def _check(self, held_minutes):
        step = self.job['steps'][0]
        requested_at = int(datetime.now().timestamp()) - held_minutes * 60
        env = {**os.environ, **step['env'], 'REQUESTED_AT': str(requested_at)}
        return subprocess.run(['bash', '-e', '-c', step['run']], env=env,
                              capture_output=True, text=True, check=False)

    def test_a_job_that_was_not_held_fails_before_starting_the_watcher(self):
        result = self._check(0)
        self.assertEqual(result.returncode, 1)
        self.assertIn('::error::', result.stdout)
        self.assertIn(wlm.WATCH_WORKFLOW, self.job['steps'][1]['run'])

    def test_a_held_job_goes_on(self):
        self.assertEqual(self._check(240).returncode, 0)

    def test_the_watcher_workflow_hands_on(self):
        text = (self.WORKFLOWS / wlm.WATCH_WORKFLOW).read_text(encoding='utf-8')
        job = yaml.safe_load(text)['jobs']['watch']
        self.assertIn('--hand-on', job['steps'][-1]['run'])
        self.assertEqual(job['permissions']['actions'], 'write')


class TestWindowBounds(unittest.TestCase):
    """The window must stay inside a single job's reach."""

    def test_run_out_covers_a_full_match(self):
        """90 minutes of play, half time, stoppage and the result being posted."""
        self.assertGreaterEqual(RUN_OUT, timedelta(minutes=120))


if __name__ == '__main__':
    unittest.main()
