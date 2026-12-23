"""Poll the J-League schedule pages while today's matches are being played.

Replaces the per-match cron entries that used to start one runner per fixture:
the setup cost of a run dwarfed the update itself, and every schedule change
meant hand-editing the workflow.  This driver instead works out from the CSVs
when today's matches run, polls for as long as they last, and exits as soon as
there is nothing left to watch -- including straight away on days with no
matches at all.

Usage:
    uv run python scripts/watch_live_matches.py --budget-minutes 300
    uv run python scripts/watch_live_matches.py --dry-run
"""
import argparse
import logging
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT / 'src'))

import pytz  # noqa: E402

from match_utils import mu  # noqa: E402

logger = logging.getLogger(__name__)

# The readers resolve their CSV paths relative to src/, so config has to be
# loaded the same way they load it.
SRC_DIR = _REPO_ROOT / 'src'
config = mu.init_config(_REPO_ROOT / 'config' / 'jleague.yaml')
config.timezone = pytz.timezone(config.timezone)

COMPETITIONS = ['J1', 'J2', 'J3']

# A match is watched from shortly before kick-off until well after the last one
# could have ended: 90 minutes of play, half time, stoppage and the wait for the
# result to be posted.
LEAD_IN = timedelta(minutes=5)
RUN_OUT = timedelta(minutes=150)

# Statuses that mean a match will not change again today.
SETTLED = ('試合終了', '試合中止', '試合不実施')

# Marker the reader puts on a match in progress (see read_jleague_matches).
LIVE_MARKER = '速報中'

# How a run hands the watch on (#373).  WATCH_WORKFLOW is this job again;
# RELAY_WORKFLOW holds for a few hours without a runner, then starts it.
WATCH_WORKFLOW = 'live-update-csv.yaml'
RELAY_WORKFLOW = 'live-watch-relay.yaml'


def load_todays_matches(today: datetime.date, csv_dir: Path = None) -> pd.DataFrame:
    """Collect every J-League match scheduled for `today`.

    Args:
        today (date): Day to look for, in the league's local timezone.
        csv_dir (Path, optional): Directory holding the CSVs. Defaults to the config path.

    Returns:
        pd.DataFrame: Matches on that day, with a 'competition' column.
    """
    wanted = today.strftime('%Y/%m/%d')
    frames = []
    for competition in COMPETITIONS:
        if csv_dir:
            path = Path(csv_dir) / f'{config.season}_allmatch_result-{competition}.csv'
        else:
            # get_csv_path() is written for a process running inside src/.
            path = (SRC_DIR / mu.get_csv_path(competition)).resolve()
        if not path.exists():
            logger.warning("No CSV for %s at %s", competition, path)
            continue
        frame = mu.read_allmatches_csv(str(path))
        frame = frame[frame['match_date'] == wanted].copy()
        frame['competition'] = competition
        frames.append(frame)

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def resolve_watch_date(now: datetime) -> datetime.date:
    """Work out which day to watch from the CSVs rather than from the clock.

    A run starts hours after the slot that asked for it often enough that the
    schedule cannot say what the run is for (#315).  Taking the current date
    meant a run landing past midnight looked for fixtures on the new day, found
    none and quit, while the evening's matches were still unsettled.

    Yesterday remains worth catching up until today's match window opens.
    An old unreported result must not take priority over today's live games.
    The look-back stops at one day.

    Args:
        now (datetime): Current time, in the league's timezone.

    Returns:
        date: The day whose matches this run should watch.
    """
    today = now.date()
    yesterday = today - timedelta(days=1)
    left_over = load_todays_matches(yesterday)
    if has_started_unfinished(left_over, yesterday, now, tzinfo=now.tzinfo):
        current = load_todays_matches(today)
        window = match_window(current, today, now, tzinfo=now.tzinfo)
        if not all_settled(current) and window is not None and window[0] <= now:
            logger.info("Today's match window has opened; watching %s", today)
            return today
        logger.info("Yesterday (%s) still has a match under way; watching that day", yesterday)
        return yesterday
    return today


def match_window(matches: pd.DataFrame, today: datetime.date, now: datetime,
                 tzinfo=None) -> tuple[datetime, datetime] | None:
    """Return the (start, end) of the period worth polling, or None.

    Fixtures whose kick-off time is not settled are ignored: they cannot anchor
    a window, and letting a blank time fall back to midnight would stretch the
    window across the whole day.

    A match already under way has no kick-off time left on the card either, so a
    job starting mid-match would otherwise find no anchor at all and quit while
    matches are still being played.  Any live match therefore anchors the window
    on the current time.

    Args:
        matches (pd.DataFrame): Today's matches.
        today (date): The day being watched.
        now (datetime): Current time, used to anchor matches already in play.
        tzinfo: Timezone to attach to the returned datetimes.

    Returns:
        tuple[datetime, datetime] | None: Window bounds, or None if nothing to watch.
    """
    if matches.empty:
        return None

    anchors = []
    for value in matches['start_time'].fillna(''):
        text = str(value).strip()
        try:
            clock = datetime.strptime(text, '%H:%M').time()
        except ValueError:
            continue  # '未定' or blank -- no usable kick-off time
        anchors.append(datetime.combine(today, clock, tzinfo=tzinfo))

    if is_live(matches):
        anchors.append(now)

    if not anchors:
        return None
    return min(anchors) - LEAD_IN, max(anchors) + RUN_OUT


def is_live(matches: pd.DataFrame) -> bool:
    """Return True when at least one match is being played right now.

    Args:
        matches (pd.DataFrame): Today's matches.

    Returns:
        bool: True if any status carries the live marker.
    """
    if matches.empty:
        return False
    return matches['status'].fillna('').str.contains(LIVE_MARKER).any()


def all_settled(matches: pd.DataFrame) -> bool:
    """Return True when no match of the day can still change.

    An empty frame counts as settled, which is right for the day-has-no-matches
    check made before the watch starts.  Inside the loop the day being watched
    is held fixed for exactly this reason: re-reading today's date emptied the
    frame at midnight and read as "everything finished" while a match was still
    being played (#311).

    Args:
        matches (pd.DataFrame): Today's matches.

    Returns:
        bool: True if every match has a settled status.
    """
    if matches.empty:
        return True
    return matches['status'].fillna('').isin(SETTLED).all()


def has_started_unfinished(matches: pd.DataFrame, today: datetime.date,
                           now: datetime, tzinfo=None) -> bool:
    """Return True when a match has kicked off and has not settled.

    Tells a genuine stall apart from an ordinary wait.  On a day with a 14:00 and
    a 19:30 kick-off nothing changes for hours in between, and counting that
    towards giving up would end the watch before the evening match (#311).

    Args:
        matches (pd.DataFrame): Today's matches.
        today (date): The day being watched.
        now (datetime): Current time.
        tzinfo: Timezone to attach to the parsed kick-off times.

    Returns:
        bool: True if some match is under way or overdue.
    """
    if matches.empty:
        return False
    unsettled = matches[~matches['status'].fillna('').isin(SETTLED)]
    if unsettled.empty:
        return False
    if is_live(unsettled):
        return True
    for value in unsettled['start_time'].fillna(''):
        text = str(value).strip()
        try:
            clock = datetime.strptime(text, '%H:%M').time()
        except ValueError:
            continue  # '未定' or blank -- cannot say whether it has started
        if datetime.combine(today, clock, tzinfo=tzinfo) <= now:
            return True
    return False


def stop_reason(matches: pd.DataFrame, stale_polls: int, max_stale: int) -> str | None:
    """Say why the watch should end, or None to keep going.

    The watch runs until every match is actually final rather than until a clock
    runs out, so an unexpected record -- a status the readers never resolve -- is
    caught by the stall count instead of running out the whole job budget.

    Args:
        matches (pd.DataFrame): Today's matches, as the CSVs now have them.
        stale_polls (int): Consecutive polls that left today's matches unchanged
            while one of them was under way.
        max_stale (int): How many such polls to accept before giving up.

    Returns:
        str | None: The reason to stop, or None to keep watching.
    """
    if all_settled(matches):
        return "every match has finished"
    if stale_polls >= max_stale:
        return (f"a match has been unfinished for {stale_polls} polls with no "
                "change; the source is not moving")
    return None


def next_unstarted_kickoff(matches: pd.DataFrame, day: datetime.date,
                           now: datetime) -> datetime | None:
    """Find the next known kick-off among fixtures still waiting to start."""
    if matches.empty:
        return None
    pending = matches[~matches['status'].fillna('').isin(SETTLED)]
    kickoffs = []
    for value in pending['start_time'].fillna(''):
        try:
            clock = datetime.strptime(str(value).strip(), '%H:%M').time()
        except ValueError:
            continue
        kickoff = datetime.combine(day, clock, tzinfo=now.tzinfo)
        if kickoff > now:
            kickoffs.append(kickoff)
    return min(kickoffs) if kickoffs else None


def choose_successor(now: datetime, budget: timedelta, cut_short: bool) -> str | None:
    """Pick the workflow that should carry the watch on after this run.

    Cron wake-ups arrive hours late and at times not at all, so leaving the next
    match to "a later run" left whole afternoons unwatched (#373).

    Only two cases start the watcher straight away: a match this run was cut off
    from, and one today that the next run can wait for within its own budget.
    Both keep that run busy, so runs cannot start each other in a tight loop.
    Everything further off, tomorrow included, goes through the relay's hold.

    Args:
        now (datetime): Current time, in the league's timezone.
        budget (timedelta): How long one run may last.
        cut_short (bool): True if the budget ended this run with a match under way.

    Returns:
        str | None: Workflow file name, or None when nothing is coming up.
    """
    if cut_short:
        return WATCH_WORKFLOW
    today = now.date()
    kickoff = next_unstarted_kickoff(load_todays_matches(today), today, now)
    if kickoff is not None:
        return WATCH_WORKFLOW if kickoff - LEAD_IN <= now + budget else RELAY_WORKFLOW
    tomorrow = today + timedelta(days=1)
    if next_unstarted_kickoff(load_todays_matches(tomorrow), tomorrow, now) is not None:
        return RELAY_WORKFLOW
    return None


def run(command: list[str], cwd: Path = None) -> subprocess.CompletedProcess:
    """Run a command, capturing its output.

    Args:
        command (list[str]): Command and arguments.
        cwd (Path, optional): Working directory.

    Returns:
        subprocess.CompletedProcess: The finished process.
    """
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)


def commit_and_push(retries: int = 3) -> bool:
    """Commit any CSV change and push it, rebasing past concurrent commits.

    A push can lose a race with the daily job or a person working on main.  One
    lost push is not worth ending the watch for -- the next poll carries the
    same data -- so a failure is reported and the loop goes on.

    Args:
        retries (int): How many times to re-try the rebase and push.

    Returns:
        bool: True if something was pushed.
    """
    status = run(['git', 'status', '--porcelain', 'docs/csv/'], cwd=_REPO_ROOT)
    if not status.stdout.strip():
        return False

    stamp = datetime.now(config.timezone).strftime('%m/%d %H:%M')
    run(['git', 'add', 'docs/csv/'], cwd=_REPO_ROOT)
    run(['git', 'commit', '-m', f'Make new csv (live update on {stamp})'], cwd=_REPO_ROOT)

    for attempt in range(1, retries + 1):
        pushed = run(['git', 'push', 'origin', 'HEAD'], cwd=_REPO_ROOT)
        if pushed.returncode == 0:
            logger.info("Pushed CSV update")
            return True
        logger.warning("Push failed (attempt %d/%d): %s",
                       attempt, retries, pushed.stderr.strip()[:200])
        rebased = run(['git', 'pull', '--rebase', 'origin', 'main'], cwd=_REPO_ROOT)
        if rebased.returncode != 0:
            logger.error("Rebase failed: %s", rebased.stderr.strip()[:200])
            run(['git', 'rebase', '--abort'], cwd=_REPO_ROOT)
            return False
    logger.error("Giving up on this push; the next poll will carry the same data")
    return False


def trigger_pages_deploy() -> bool:
    """Ask GitHub to rebuild the site after a push.

    A push made with GITHUB_TOKEN does not start a workflow, so the commits this
    driver makes never reach the site on their own -- deploy-pages.yaml has to be
    dispatched explicitly.  A failure here is not worth ending the watch for: the
    next poll pushes the same data and dispatches again.

    Returns:
        bool: True if the deploy was dispatched.
    """
    dispatched = run(['gh', 'workflow', 'run', 'deploy-pages.yaml'], cwd=_REPO_ROOT)
    if dispatched.returncode != 0:
        logger.warning("Could not dispatch the Pages deploy: %s",
                       dispatched.stderr.strip()[:200])
        return False
    logger.info("Dispatched the Pages deploy")
    return True


def start_successor(workflow: str, now: datetime) -> bool:
    """Dispatch the workflow that carries the watch on.

    A failure is reported on the run page but does not fail the job: the cron
    wake-ups are still there to pick the watch up.

    Args:
        workflow (str): WATCH_WORKFLOW or RELAY_WORKFLOW.
        now (datetime): Current time; the relay checks its hold against it.

    Returns:
        bool: True if the workflow was dispatched.
    """
    command = ['gh', 'workflow', 'run', workflow]
    if workflow == RELAY_WORKFLOW:
        command += ['-f', f'requested_at={int(now.timestamp())}']
    dispatched = run(command, cwd=_REPO_ROOT)
    if dispatched.returncode != 0:
        print(f"::warning::Could not hand the live watch on to {workflow}: "
              f"{dispatched.stderr.strip()[:200]}")
        return False
    logger.info("Handed the watch on to %s", workflow)
    return True


def reader_warnings(stderr: str) -> list[str]:
    """Pick the reader's warnings out of its log.

    A poll that succeeds still has something to say when the page disagrees with
    the CSV.  Every line of a 60-poll watch would bury the job log, so only what
    the reader itself flagged is forwarded.

    Args:
        stderr (str): The reader's captured stderr.

    Returns:
        list[str]: The warning and error lines, in order.
    """
    return [line for line in stderr.splitlines()
            if any(f'[{level}]' in line for level in ('WARNING', 'ERROR', 'CRITICAL'))]


def poll_once() -> None:
    """Fetch the J-League CSVs once."""
    result = run([sys.executable, 'read_jleague_matches.py'], cwd=_REPO_ROOT / 'src')
    if result.returncode != 0:
        logger.error("Reader failed: %s", result.stderr.strip()[-500:])
        return
    logger.info("Reader finished")
    for line in reader_warnings(result.stderr):
        logger.warning("Reader: %s", line.strip())


def parse_args() -> argparse.Namespace:
    """Parse the command line.

    Returns:
        argparse.Namespace: Parsed arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interval', type=int, default=5,
                        help='minutes between polls (default: 5)')
    parser.add_argument('--budget-minutes', type=int, default=300,
                        help='how long this job may run (default: 300)')
    parser.add_argument('--dry-run', action='store_true',
                        help='report the window and exit without polling')
    parser.add_argument('--no-push', action='store_true',
                        help='poll and update the CSVs but leave them uncommitted')
    parser.add_argument('--no-deploy', action='store_true',
                        help='commit and push but do not dispatch the Pages deploy')
    parser.add_argument('--max-stale-polls', type=int, default=12,
                        help='give up after this many unchanged polls while a '
                             'match is under way (default: 12)')
    parser.add_argument('--hand-on', action='store_true',
                        help='start the next watcher run when a match is left '
                             'for it (meant for the workflow, not local runs)')
    return parser.parse_args()


def watch(args: argparse.Namespace) -> bool:
    """Watch the day's matches until they are over or the budget runs out.

    Args:
        args (argparse.Namespace): Parsed command line.

    Returns:
        bool: True if the budget cut the watch off with a match under way.
    """
    tzinfo = config.timezone
    now = datetime.now(tzinfo)
    deadline = now + timedelta(minutes=args.budget_minutes)

    # Keep an overnight match's date until the next day's games need watching;
    # merely reaching midnight must not discard it (#311).
    watch_date = resolve_watch_date(now)
    matches = load_todays_matches(watch_date)
    window = match_window(matches, watch_date, now, tzinfo=now.tzinfo)
    if window is None:
        logger.info("No match with a known kick-off today; nothing to watch")
        return False

    start, end = window
    logger.info("Today's window: %s - %s (%d matches)",
                start.strftime('%H:%M'), end.strftime('%H:%M'), len(matches))

    if all_settled(matches):
        logger.info("Every match today is already settled; nothing to watch")
        return False
    if now >= end and not has_started_unfinished(matches, watch_date, now,
                                                 tzinfo=now.tzinfo):
        logger.info("Today's matches are already over; nothing to watch")
        return False
    if start > deadline:
        logger.info("Window starts after this job's budget (%s); the next run takes it",
                    deadline.strftime('%H:%M'))
        return False

    if args.dry_run:
        logger.info("Dry run: would poll every %d min until %s at the latest",
                    args.interval, deadline.strftime('%H:%M'))
        return False

    if now < start:
        wait = (start - now).total_seconds()
        logger.info("Waiting %.0f min until kick-off", wait / 60)
        time.sleep(wait)

    # The window's end no longer stops the loop: a match that runs past it is
    # exactly the case this watch exists for.  What ends the watch is every match
    # being final, the source going quiet, or the job budget.
    stale_polls = 0
    previous = matches
    while True:
        now = datetime.now(tzinfo)
        if watch_date < now.date():
            candidate = resolve_watch_date(now)
            if candidate != watch_date:
                logger.info("Handing watch over from %s to %s", watch_date, candidate)
                watch_date = candidate
                previous = load_todays_matches(watch_date)
                stale_polls = 0
                window = match_window(previous, watch_date, now, tzinfo=now.tzinfo)
                if window is not None and not all_settled(previous):
                    if window[0] >= deadline:
                        logger.info("Next day's window is beyond this job's budget")
                        return False
                    if now < window[0]:
                        time.sleep((window[0] - now).total_seconds())
        poll_once()
        if args.no_push:
            logger.info("--no-push: leaving any change uncommitted")
        else:
            pushed = commit_and_push()
            if pushed and not args.no_deploy:
                trigger_pages_deploy()

        today = load_todays_matches(watch_date)
        now = datetime.now(tzinfo)
        # Only a poll that left today's matches as they were, with one of them
        # under way, counts as a stall.  Whether there was anything to push says
        # nothing about that: every fetch rewrites csv_timestamp.csv (#313).
        if not today.equals(previous) or not has_started_unfinished(
                today, watch_date, now, tzinfo=now.tzinfo):
            stale_polls = 0
        else:
            stale_polls += 1
        previous = today

        reason = stop_reason(today, stale_polls, args.max_stale_polls)
        if reason:
            logger.info("Watch status for %s: %s", watch_date, reason)
            if not all_settled(today):
                # Report an unresolved result even when later games are still
                # worth watching within this job's budget.
                print(f"::warning::Live watch stalled on {watch_date}: {reason}")
            if watch_date < now.date():
                current = load_todays_matches(now.date())
                window = match_window(current, now.date(), now, tzinfo=now.tzinfo)
                if not all_settled(current) and window is not None and window[0] < deadline:
                    logger.info("Handing watch over from %s to %s", watch_date, now.date())
                    watch_date = now.date()
                    previous = current
                    stale_polls = 0
                    if now < window[0]:
                        time.sleep((window[0] - now).total_seconds())
                    continue
            kickoff = next_unstarted_kickoff(today, watch_date, now)
            if kickoff is not None and kickoff < deadline:
                logger.info("Waiting until the next kick-off at %s", kickoff.strftime('%H:%M'))
                stale_polls = 0
                time.sleep((kickoff - now).total_seconds())
                continue
            return False

        if now + timedelta(minutes=args.interval) >= deadline:
            logger.info("Reached the end of this job's budget")
            return has_started_unfinished(today, watch_date, now, tzinfo=now.tzinfo)
        time.sleep(args.interval * 60)


def main() -> int:
    """Entry point.

    Returns:
        int: Process exit code.
    """
    args = parse_args()
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s [%(levelname)s] %(message)s',
                        datefmt='%H:%M:%S')

    cut_short = watch(args)
    if args.hand_on and not args.dry_run:
        now = datetime.now(config.timezone)
        workflow = choose_successor(now, timedelta(minutes=args.budget_minutes), cut_short)
        if workflow:
            start_successor(workflow, now)
    return 0


if __name__ == '__main__':
    sys.exit(main())
