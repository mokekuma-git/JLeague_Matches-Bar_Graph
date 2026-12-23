"""Tests for scripts/add_match_number.py"""
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))

import add_match_number as amn  # noqa: E402
from add_match_number import IncompleteSeason, number_matches  # noqa: E402

SOURCE_COLUMNS = ['大会', '試合日', 'ホーム', 'アウェイ', 'match_card_id']


def _published(*rows) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=['match_date', 'section_no', 'home_team', 'away_team',
                                        'home_goal', 'status'], dtype=str)
    frame.insert(2, 'match_index_in_section',
                 (frame.groupby('section_no').cumcount() + 1).astype(str))
    return frame


def _source(*rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=[*amn.KEY, 'match_number'], dtype=str)


@pytest.fixture
def folders(tmp_path, monkeypatch):
    """Point the script at empty published and source folders."""
    for name, folder in (('CSV_DIR', 'docs'), ('SOURCE_DIR', 'source')):
        (tmp_path / folder).mkdir()
        monkeypatch.setattr(amn, name, tmp_path / folder)
    return tmp_path


def test_numbers_are_joined_and_sections_follow_the_site_order():
    published = _published(('2025/02/14', '1', 'Ｇ大阪', 'Ｃ大阪', '2', '試合終了'),
                           ('2025/02/15', '1', '湘南', '鹿島', '1', '試合終了'),
                           ('2025/02/22', '2', '鹿島', '東京Ｖ', '4', '試合終了'),
                           ('2025/05/01', '10', '東京Ｖ', '湘南', '0', '試合終了'))
    source = _source(('2025/05/01', '東京Ｖ', '湘南', '104'),
                     ('2025/02/15', '湘南', '鹿島', '102'),
                     ('2025/02/14', 'Ｇ大阪', 'Ｃ大阪', '101'),
                     ('2025/02/22', '鹿島', '東京Ｖ', '103'))

    result = number_matches(published, source)

    # Section 10 stays behind section 2 although it comes first as text.
    assert list(result['match_number']) == ['102', '101', '103', '104']
    assert list(result['match_index_in_section']) == [1, 2, 1, 1]
    assert list(result['home_goal']) == ['1', '2', '4', '0']
    assert result.columns[-1] == 'match_number'


def test_a_match_decided_on_penalties_is_over():
    published = _published(('2026/02/06', '1', '京都', '神戸', '1', '試合終了(1 PK 4)'))
    result = number_matches(published, _source(('2026/02/06', '京都', '神戸', '1')))
    assert list(result['match_number']) == ['1']


@pytest.mark.parametrize(('status', 'source', 'reason'), [
    ('ＶＳ', [('2025/02/14', 'A', 'B', '1')], 'not over'),
    ('後半10分(速報中)', [('2025/02/14', 'A', 'B', '1')], 'not over'),
    ('試合終了', [('2025/02/15', 'A', 'B', '1')], 'no number'),
    ('試合終了', [('2025/02/14', 'A', 'B', '')], 'no number'),
    ('試合終了', [('2025/02/14', 'A', 'B', '1'), ('2025/02/14', 'A', 'B', '2')], 'share a date'),
])
def test_a_season_that_cannot_be_numbered_as_a_whole_is_refused(status, source, reason):
    with pytest.raises(IncompleteSeason, match=reason):
        number_matches(_published(('2025/02/14', '1', 'A', 'B', '1', status)), _source(*source))


def test_one_number_for_two_matches_is_refused():
    published = _published(('2025/02/14', '1', 'A', 'B', '1', '試合終了'),
                           ('2025/02/14', '1', 'C', 'D', '1', '試合終了'))
    source = _source(('2025/02/14', 'A', 'B', '1'), ('2025/02/14', 'C', 'D', '1'))
    with pytest.raises(IncompleteSeason, match='more than one match'):
        number_matches(published, source)


def test_a_whole_year_file_is_narrowed_to_the_league(folders):
    """The satellite league can field the same two clubs on the same day."""
    pd.DataFrame([['Ｊ１ １ｓｔ', '03/07(土)', '鹿島', '清水', '10'],
                  ['Ｊサテライト', '03/07(土)', '鹿島', '清水', '99']],
                 columns=SOURCE_COLUMNS).to_csv(folders / 'source' / '2015.csv')

    source = amn.read_source('2015A', 'J1')

    assert source.to_dict('records') == [{'match_date': '2015/03/07', 'home_team': '鹿島',
                                          'away_team': '清水', 'match_number': '10'}]


@pytest.mark.parametrize(('season', 'competition', 'name'), [
    ('2026East', 'J1', '2026_frame35.csv'),
    ('2026WestB', 'J2', '2026_frame36.csv'),
    ('26-27', 'J3', '26_27_frame3.csv'),
])
def test_later_seasons_are_read_from_their_league_frame(folders, season, competition, name):
    pd.DataFrame([['any', '27/02/14(日)', 'A', 'B', '7']],
                 columns=SOURCE_COLUMNS).to_csv(folders / 'source' / name)

    assert list(amn.read_source(season, competition)['match_date']) == ['2027/02/14']


def test_updating_a_file_twice_changes_nothing_more(folders):
    pd.DataFrame([['Ｊ３', '25/02/15(土)', 'A', 'B', '7']],
                 columns=SOURCE_COLUMNS).to_csv(folders / 'source' / '2025.csv')
    path = folders / 'docs' / '2025_allmatch_result-J3.csv'
    _published(('2025/02/15', '1', 'A', 'B', '1', '試合終了')).to_csv(path)

    assert amn.update_file(path)
    assert not amn.update_file(path)


def test_only_a_season_asked_for_by_name_fails_the_run(folders, monkeypatch):
    path = folders / 'docs' / '26-27_allmatch_result-J1.csv'
    _published(('2027/02/13', '20', 'A', 'B', '', 'ＶＳ')).to_csv(path)
    before = path.read_text(encoding='utf-8')

    for argv, code in ((['--season', '26-27'], 1), (['--all'], 0)):
        monkeypatch.setattr(sys, 'argv', ['add_match_number', *argv])
        assert amn.main() == code
    assert path.read_text(encoding='utf-8') == before
