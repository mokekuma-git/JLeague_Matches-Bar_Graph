"""Add the data site's match numbers to finished J.League season CSVs.

The live reader takes its matches from jleague.jp, which has no such number;
data.j-league.or.jp assigns one (match_card_id) to every match.  Once a season
is over, this joins the two on date and teams and also puts the matches of each
section in the data site's order.

A season is written only if every one of its matches is over and finds its
number, so a file never ends up half numbered.  Running it again changes nothing.

Usage:
    uv run python scripts/add_match_number.py --season 2025
    uv run python scripts/add_match_number.py --season 26-27 --competition J1
    uv run python scripts/add_match_number.py --all
"""
import argparse
import logging
from pathlib import Path
import re
import sys

import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT / 'src'))

from set_config import Config  # noqa: E402

logger = logging.getLogger(__name__)

config = Config(Path(__file__).parent / 'legacy' / 'old_matches.yaml')

CSV_DIR = _REPO_ROOT / 'docs' / 'csv'
SOURCE_DIR = _REPO_ROOT / 'csv'
COMPETITIONS = ('J1', 'J2', 'J3')
# A shoot-out is written into the status: '試合終了(5 PK 4)'.
SETTLED = ('試合終了', '試合中止', '試合不実施')
KEY = ['match_date', 'home_team', 'away_team']


class IncompleteSeason(ValueError):
    """The season cannot be numbered as a whole, so nothing was written."""


def _source_label(season: str) -> str:
    """Return the season part of the source file names (2015A -> 2015, 26-27 -> 26_27)."""
    if re.match(r'\d{2}-\d{2}', season):
        return season[:5].replace('-', '_')
    return season[:4]


def _match_date(text: str) -> str:
    """Normalize '02/14(金)' style dates, which may or may not carry a year.

    Dates without a year are left as month and day for the caller to complete.
    """
    date_text = re.sub(r'\(.*\)', '', text)
    return f'20{date_text}' if re.fullmatch(r'\d{2}/\d{2}/\d{2}', date_text) else date_text


def read_source(season: str, competition: str) -> pd.DataFrame:
    """Read the data site's rows for one league season, in the site's order.

    Args:
        season (str): Season as in the published file name (e.g. '2015A', '26-27').
        competition (str): 'J1', 'J2' or 'J3'.

    Returns:
        pd.DataFrame: match_date, home_team, away_team and match_number.

    Raises:
        IncompleteSeason: If no source file has been fetched for the season.
    """
    label = _source_label(season)
    names = config.league_name[COMPETITIONS.index(competition)]
    paths = [SOURCE_DIR / f'{label}_frame{frame}.csv'
             for frame in config.league_frames[competition]]
    frames = [pd.read_csv(path, dtype=str, index_col=0, keep_default_na=False)
              for path in paths if path.exists()]
    whole_year = SOURCE_DIR / f'{label}.csv'
    if not frames and whole_year.exists():
        rows = pd.read_csv(whole_year, dtype=str, index_col=0, keep_default_na=False)
        frames = [rows[rows['大会'].isin(names)]]
    if not frames:
        raise IncompleteSeason(f'no source rows; fetch csv/{label}_frame*.csv first')

    rows = pd.concat(frames, ignore_index=True)
    dates = rows['試合日'].map(_match_date)
    return pd.DataFrame({
        'match_date': dates.where(dates.str.count('/') == 2, f'{label}/' + dates),
        'home_team': rows['ホーム'],
        'away_team': rows['アウェイ'],
        'match_number': rows['match_card_id'],
    })


def number_matches(matches: pd.DataFrame, source: pd.DataFrame) -> pd.DataFrame:
    """Attach match_number and order each section as the data site does.

    Args:
        matches (pd.DataFrame): Published CSV rows, all as strings.
        source (pd.DataFrame): Rows from read_source().

    Returns:
        pd.DataFrame: The same matches with match_number as the last column.

    Raises:
        IncompleteSeason: If a match is not over, or not found exactly once.
    """
    unsettled = matches[~matches['status'].str.startswith(SETTLED)]
    if not unsettled.empty:
        raise IncompleteSeason(f'{len(unsettled)} of {len(matches)} matches are not over')

    source = source.assign(_position=range(len(source)))
    wanted = source.merge(matches[KEY], on=KEY)
    if wanted.duplicated(KEY).any():
        raise IncompleteSeason('source rows share a date and teams')

    result = matches.drop(columns='match_number', errors='ignore').merge(
        source, on=KEY, how='left')
    missing = result[~result['match_number'].fillna('').str.fullmatch(r'\d+')]
    if not missing.empty:
        example = ' '.join(missing.iloc[0][KEY])
        raise IncompleteSeason(f'{len(missing)} matches have no number, e.g. {example}')
    if result['match_number'].duplicated().any():
        raise IncompleteSeason('a number belongs to more than one match')

    result = result.assign(_section=result['section_no'].astype(int)) \
        .sort_values(['_section', '_position'], kind='stable').reset_index(drop=True)
    result['match_index_in_section'] = result.groupby('section_no').cumcount() + 1
    return result.drop(columns=['_section', '_position'])


def update_file(path: Path) -> bool:
    """Number one published CSV.

    csv_timestamp.csv is left alone: the site shows it as the age of the results,
    and no result changes here.

    Args:
        path (Path): A '{season}_allmatch_result-{competition}.csv' file.

    Returns:
        bool: True if the file changed.
    """
    season, competition = re.fullmatch(r'(.+)_allmatch_result-(J[123])\.csv', path.name).groups()
    matches = pd.read_csv(path, dtype=str, index_col=0, keep_default_na=False)
    text = number_matches(matches, read_source(season, competition)).to_csv(lineterminator='\n')
    if text == path.read_text(encoding='utf-8'):
        return False
    path.write_text(text, encoding='utf-8')
    return True


def main() -> int:
    """Entry point.

    Returns:
        int: 1 if a season asked for could not be numbered, otherwise 0.
    """
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--season', nargs='+',
                        help="season as in the file name; '2026' also covers 2026East and so on")
    target.add_argument('--all', action='store_true', help='every season on file')
    parser.add_argument('--competition', nargs='+', choices=COMPETITIONS, default=COMPETITIONS)
    args = parser.parse_args()

    paths = [path for competition in args.competition
             for path in sorted(CSV_DIR.glob(f'*_allmatch_result-{competition}.csv'))
             if args.all or any(path.name.startswith(season) for season in args.season)]
    if not paths:
        parser.error('no published CSV matches the given season')

    failed = 0
    for path in paths:
        try:
            logger.info('%s: %s', path.name, 'updated' if update_file(path) else 'unchanged')
        except IncompleteSeason as reason:
            # With --all a season still being played is expected, not a failure.
            failed += not args.all
            logger.warning('%s: left as it is: %s', path.name, reason)
    return 1 if failed else 0


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    sys.exit(main())
