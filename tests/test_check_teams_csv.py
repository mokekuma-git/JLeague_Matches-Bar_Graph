"""Tests for scripts/check_teams_csv.py"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))

from check_teams_csv import check_season  # noqa: E402


def _rows(*matches) -> list[dict]:
    """Build CSV rows from (home, away[, group[, away_group]])."""
    keys = ('home_team', 'away_team', 'group', 'away_group')
    return [dict(zip(keys, match)) for match in matches]


# Two groups that also meet each other, as in the U-21 J.League.
GROUPS = {'shown_groups': ['EAST', 'WEST'], 'group_team_count': {'EAST': 3, 'WEST': 2}}
GROUP_MATCHES = [('A', 'B', 'EAST', ''), ('B', 'C', 'EAST', ''), ('X', 'Y', 'WEST', '')]


def test_matching_names_pass():
    assert check_season({}, {'team_count': 3, 'teams': ['A', 'B', 'C']},
                        _rows(('A', 'B'), ('B', 'C'))) == []


def test_a_club_renamed_by_the_official_site_is_reported_on_both_sides():
    """The WE League case: a Roman numeral became a full-width letter (#387)."""
    errors = check_season({}, {'team_count': 2, 'teams': ['\u2160神戸', '浦和']},
                          _rows(('\uff29神戸', '浦和')))

    assert len(errors) == 2
    assert "holds 3 clubs, not 2 (listed without a match: ['\u2160神戸'])" in errors[0]
    assert "in the CSV but not in teams: ['\uff29神戸']" in errors[1]


def test_a_listed_club_that_never_took_part_is_reported():
    errors = check_season({}, {'team_count': 2, 'teams': ['A', 'B', 'C']}, _rows(('A', 'B')))

    assert errors == ["the table holds 3 clubs, not 2 (listed without a match: ['C'])"]


def test_a_club_missing_from_the_list_is_reported_even_when_the_count_fits():
    """The table looks right then, but the club has lost its place in the order."""
    errors = check_season({}, {'team_count': 3, 'teams': ['A', 'B']}, _rows(('A', 'B'), ('B', 'C')))

    assert errors == ["in the CSV but not in teams: ['C']"]


def test_an_outsider_is_reported_without_a_list():
    errors = check_season({}, {'team_count': 2, 'teams': []}, _rows(('A', 'B'), ('A', 'Z')))

    assert errors == ['the table holds 3 clubs, not 2 (listed without a match: none)']


def test_fewer_clubs_than_configured_pass():
    """A schedule published in parts, a withdrawn club or a seeded one."""
    assert check_season({}, {'team_count': 4, 'teams': ['A', 'B', 'C', 'D']},
                        _rows(('A', 'B'))) == []


def test_interleague_opponents_count_in_their_own_group():
    rows = _rows(*GROUP_MATCHES, ('A', 'X', 'EAST', 'WEST'), ('Y', 'C', 'WEST', 'EAST'))

    assert check_season(GROUPS, {'team_count': 3, 'teams': []}, rows) == []


def test_interleague_opponents_without_away_group_are_reported():
    """No group size is needed to notice it: each club belongs to one group."""
    rows = _rows(*GROUP_MATCHES, ('A', 'X', 'EAST', ''))

    assert check_season({'shown_groups': ['EAST', 'WEST']}, {'team_count': 5, 'teams': []},
                        rows) == ["in more than one group: ['X']"]
    assert 'group EAST holds 4 clubs, not 3' in check_season(GROUPS, {'team_count': 3}, rows)[0]


def test_groups_the_view_hides_are_left_out():
    rows = _rows(*GROUP_MATCHES, ('A', 'X', 'Playoff', ''))

    assert check_season(GROUPS, {'team_count': 3, 'teams': []}, rows) == []


def test_group_sizes_cascade_from_the_competition_and_the_total():
    rows = _rows(*GROUP_MATCHES)
    shown = {'shown_groups': ['EAST', 'WEST']}

    # One number stands for every shown group.
    assert len(check_season({**shown, 'group_team_count': 2}, {'team_count': 3}, rows)) == 1
    # A group without its own size falls back to team_count.
    assert check_season(shown, {'team_count': 3, 'group_team_count': {'WEST': 2}}, rows) == []


def test_renamed_clubs_are_compared_after_the_rename():
    comp = {'team_rename_map': {'オーストラリア': '豪州'}}

    assert check_season(comp, {'team_count': 2, 'teams': ['日本', 'オーストラリア']},
                        _rows(('日本', '豪州'), ('オーストラリア', '日本'))) == []
