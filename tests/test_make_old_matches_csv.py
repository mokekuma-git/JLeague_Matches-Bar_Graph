from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from make_old_matches_csv import (
    _assign_jleaguecup_section_no,
    _classify_jyouthcup_stage,
    _convert_feeder_placeholder,
    _derive_status,
    _extract_match_numbers,
    _jleaguecup_round_sort_key,
    _jyouthcup_round_sort_key,
    _season_label,
    config,
    make_each_csv,
    make_jleaguecup_csv,
    make_jyouthcup_csv,
    make_u21_csv,
)


def test_derive_status_maps_played_and_unplayed_scores() -> None:
    assert _derive_status('1-0') == '試合終了'
    assert _derive_status('1-1(PK4-5)') == '試合終了'
    assert _derive_status('中止') == '試合中止'
    assert _derive_status('試合不実施') == '試合不実施'
    assert _derive_status('', date.today() + timedelta(days=1)) == 'ＶＳ'
    assert _derive_status(None, date.today() - timedelta(days=1)) == '試合中止'


@pytest.mark.parametrize('score', ['vs', 'VS', 'ＶＳ', 'ｖｓ'])
@pytest.mark.parametrize('match_date', [None, '2000/01/01', '2026/10/03', '2099/01/01'])
def test_explicit_unplayed_score_does_not_become_cancelled(score, match_date) -> None:
    """SFMS01's vs is still scheduled when a result has not been posted yet."""
    assert _derive_status(score, match_date) == 'ＶＳ'


def test_blank_score_on_today_is_not_a_cancellation() -> None:
    assert _derive_status('', date.today()) == 'ＶＳ'


def test_make_each_csv_adds_status_for_legacy_league_csv(tmp_path: Path) -> None:
    src = pd.DataFrame(
        [
            {
                '年度': 2020,
                '大会': 'Ｊ１',
                '試合日': '02/21(金)',
                '節': '第1節',
                'K/O時刻': '19:00',
                'スタジアム': '国立',
                'ホーム': 'A',
                'アウェイ': 'B',
                'スコア': '1-0',
                'インターネット中継・TV放送': 'DAZN',
                '入場者数': 10000,
            },
            {
                '年度': 2020,
                '大会': 'Ｊ１',
                '試合日': '02/22(土)',
                '節': '第1節',
                'K/O時刻': '14:00',
                'スタジアム': '埼玉',
                'ホーム': 'C',
                'アウェイ': 'D',
                'スコア': '中止',
                'インターネット中継・TV放送': 'NHK',
                '入場者数': 20000,
            },
        ]
    )
    csv_path = tmp_path / '2020.csv'
    src.to_csv(csv_path)

    result = make_each_csv(str(csv_path), 0)

    season = result['2020']
    assert 'status' in season.columns
    assert season['status'].tolist() == ['試合終了', '試合中止']
    assert season.columns.tolist()[:10] == [
        'match_date',
        'section_no',
        'match_index_in_section',
        'start_time',
        'stadium',
        'home_team',
        'home_goal',
        'away_goal',
        'away_team',
        'status',
    ]


def test_make_each_csv_marks_future_blank_score_as_vs(tmp_path: Path) -> None:
    future = date.today() + timedelta(days=30)
    src = pd.DataFrame(
        [
            {
                '年度': future.year,
                '大会': 'Ｊ１',
                '試合日': future.strftime('%m/%d(日)'),
                '節': '第1節',
                'K/O時刻': '14:00',
                'スタジアム': '埼玉',
                'ホーム': 'C',
                'アウェイ': 'D',
                'スコア': '',
                'インターネット中継・TV放送': 'NHK',
                '入場者数': 20000,
            },
        ]
    )
    csv_path = tmp_path / 'future.csv'
    src.to_csv(csv_path)

    result = make_each_csv(str(csv_path), 0)

    season = result[str(future.year)]
    assert season['status'].tolist() == ['ＶＳ']


# --- JLeagueCup (Levain Cup / ルヴァンカップ) helpers -----------------------------------


def test_season_label_cross_year_and_plain() -> None:
    """'YYYY/YY' シーズン (2026/27 onward) becomes 'YY-YY'; anything else falls back to str(year)."""
    assert _season_label('2026/27', 2026) == '26-27'
    assert _season_label(2025, 2025) == '2025'
    assert _season_label('2025', 2025) == '2025'
    assert _season_label('2026Jユース', 1026) == '2026'
    assert _season_label('2026特別', 1026) == '2026'


def test_jleaguecup_round_sort_key_orders_rounds_by_progression() -> None:
    """Rounds sort by tournament progression, not by any date, so callers can order
    section_no correctly even when a later round is played before an earlier one."""
    rounds = ['決勝', '4回戦', '準決勝', '1回戦', 'プレーオフラウンド', '3回戦', '準々決勝', '2回戦']
    ordered = sorted(rounds, key=_jleaguecup_round_sort_key)
    assert ordered == [
        '1回戦', '2回戦', '3回戦', '4回戦',
        'プレーオフラウンド', '準々決勝', '準決勝', '決勝',
    ]


def test_convert_feeder_placeholder() -> None:
    """'[N]w'/'[N]l' become the frontend's feeder-reference notation; other values pass through."""
    assert _convert_feeder_placeholder('[39]w') == 'No.39の勝者'
    assert _convert_feeder_placeholder('[40]l') == 'No.40の敗者'
    assert _convert_feeder_placeholder('鹿島') == '鹿島'


def test_extract_match_numbers_requires_full_coverage() -> None:
    """Only usable when every row has マッチＮｏ［N］; a single miss means 'fall back' (None)."""
    all_present = pd.Series(['マッチＮｏ［１］／DAZN', 'マッチＮｏ［１３］／DAZN'])
    extracted = _extract_match_numbers(all_present)
    assert extracted is not None
    assert extracted.tolist() == ['1', '13']

    partial = pd.Series(['マッチＮｏ［１］／DAZN', 'DAZNのみ'])
    assert _extract_match_numbers(partial) is None


def test_assign_jleaguecup_section_no_orders_by_round_not_date() -> None:
    """4回戦 played before 3回戦 (2026: seeded clubs on 10/03 vs 3回戦 on 10/14) must not
    invert section_no; ordering follows round progression, not first match date."""
    df = pd.DataFrame([
        {'round': '4回戦', 'match_date': '2026/10/03', 'leg': '', 'home_team': 'G', 'away_team': 'H'},
        {'round': '1回戦', 'match_date': '2026/09/02', 'leg': '', 'home_team': 'A', 'away_team': 'B'},
        {'round': '3回戦', 'match_date': '2026/10/14', 'leg': '', 'home_team': 'E', 'away_team': 'F'},
        {'round': '2回戦', 'match_date': '2026/09/29', 'leg': '', 'home_team': 'C', 'away_team': 'D'},
    ])

    result = _assign_jleaguecup_section_no(df)

    by_round = result.set_index('round')['section_no']
    assert by_round['1回戦'] == -4
    assert by_round['2回戦'] == -3
    assert by_round['3回戦'] == -2
    assert by_round['4回戦'] == -1


@pytest.fixture
def redirected_jleaguecup_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point make_jleaguecup_csv's I/O paths at tmp_path so tests never touch csv/ or docs/csv/."""
    monkeypatch.setattr(config.match_data, 'csv_path_format', str(tmp_path / '{year}.csv'))
    monkeypatch.setattr(config.match_data, 'csv_path_format_with_frame',
                         str(tmp_path / '{season}_frame{frame}.csv'))
    monkeypatch.setattr(config.match_data, 'league_csv_path',
                         str(tmp_path / '{season}_allmatch_result-{competition}.csv'))
    monkeypatch.setattr(config.paths, 'timestamp_file', str(tmp_path / 'csv_timestamp.csv'))
    return tmp_path


def _jleaguecup_source_row(
    *, season: str, competition: str, section: str, match_date: str,
    home: str, away: str, score: str, broadcast: str, match_card_id: int,
    stadium: str = 'テストＳ',
) -> dict:
    return {
        'シーズン': season,
        '大会': competition,
        '節': section,
        '試合日': match_date,
        'K/O時刻': '19:00',
        'ホーム': home,
        'スコア': score,
        'アウェイ': away,
        'スタジアム': stadium,
        '入場者数': 1000,
        'インターネット中継・TV放送': broadcast,
        'match_card_id': match_card_id,
    }


def test_make_jleaguecup_csv_2026_round_order_and_placeholders(
        redirected_jleaguecup_paths: Path) -> None:
    """End-to-end regression for the 2026/27 ルヴァンカップ pipeline: season label,
    round-order section_no (not date order), マッチＮｏ-based match_number, and
    bracket-feeder placeholder conversion for a not-yet-decided later round."""
    rows = [
        _jleaguecup_source_row(
            season='2026/27', competition='ルヴァンカップ 1stラウンド',
            section='１回戦第１日', match_date='26/09/02(水)', home='Ａ', away='Ｂ',
            score='1-0', broadcast='マッチＮｏ［１］／テレビ', match_card_id=90001,
        ),
        _jleaguecup_source_row(
            season='2026/27', competition='ルヴァンカップ 1stラウンド',
            section='２回戦第１日', match_date='26/09/29(火)', home='Ｃ', away='Ｄ',
            score='2-1', broadcast='マッチＮｏ［２］／テレビ', match_card_id=90002,
        ),
        # 3回戦: later date (10/14), not yet played
        _jleaguecup_source_row(
            season='2026/27', competition='ルヴァンカップ 1stラウンド',
            section='３回戦第１日', match_date='26/10/14(水)', home='Ｅ', away='Ｆ',
            score='vs', stadium='●未定●', broadcast='マッチＮｏ［３］', match_card_id=90003,
        ),
        # 4回戦 (seeded clubs' day): earlier date (10/03) than 3回戦, must still sort after it
        _jleaguecup_source_row(
            season='2026/27', competition='ルヴァンカップ 1stラウンド',
            section='４回戦第１日', match_date='26/10/03(土)', home='Ｇ', away='Ｈ',
            score='vs', broadcast='マッチＮｏ［４］', match_card_id=90004,
        ),
        # 4回戦 second day: feeder placeholders referencing match numbers 3 and 4
        _jleaguecup_source_row(
            season='2026/27', competition='ルヴァンカップ 1stラウンド',
            section='４回戦第２日', match_date='26/10/28(水)', home='[3]w', away='[4]l',
            score='vs', stadium='●未定●', broadcast='マッチＮｏ［５］', match_card_id=90005,
        ),
    ]
    pd.DataFrame(rows).to_csv(redirected_jleaguecup_paths / '2026.csv')

    make_jleaguecup_csv(2026)

    outfile = redirected_jleaguecup_paths / '26-27_allmatch_result-JLeagueCup.csv'
    assert outfile.exists()
    result = pd.read_csv(outfile, index_col=0)

    # Season label: '2026/27' → '26-27'
    by_round = result.set_index('round')['section_no']
    assert by_round['1回戦'] == -4
    assert by_round['2回戦'] == -3
    assert by_round['3回戦'] == -2
    assert (result.loc[result['round'] == '4回戦', 'section_no'] == -1).all()

    # マッチＮｏ present on every row → used as match_number (not match_card_id)
    assert sorted(result['match_number'].tolist()) == [1, 2, 3, 4, 5]

    # Feeder placeholders converted to the frontend's "No.N の勝者/敗者" notation
    placeholder_row = result[result['match_number'] == 5].iloc[0]
    assert placeholder_row['home_team'] == 'No.3の勝者'
    assert placeholder_row['away_team'] == 'No.4の敗者'

    # Future, not-yet-played rows get ＶＳ status and empty goals
    unplayed = result[result['match_number'].isin([3, 4, 5])]
    assert (unplayed['status'] == 'ＶＳ').all()
    assert unplayed['home_goal'].isna().all()

    # Already-played rows keep normal scoring
    played = result[result['match_number'].isin([1, 2])]
    assert (played['status'] == '試合終了').all()


def test_make_jleaguecup_csv_match_number_fallback_to_match_card_id(
        redirected_jleaguecup_paths: Path) -> None:
    """When even one cup row lacks マッチＮｏ［N］, match_number falls back to
    match_card_id for the whole year (2025 semantics: only 48/69 rows carried it)."""
    rows = [
        _jleaguecup_source_row(
            season='2025', competition='ＹＬＣ 1stラウンド',
            section='１回戦', match_date='25/03/20(木)', home='Ａ', away='Ｂ',
            score='1-0', broadcast='マッチＮｏ［１］／テレビ', match_card_id=80001,
        ),
        _jleaguecup_source_row(
            season='2025', competition='ＹＬＣ 1stラウンド',
            section='１回戦', match_date='25/03/20(木)', home='Ｃ', away='Ｄ',
            score='2-1', broadcast='テレビのみ（マッチＮｏ無し）', match_card_id=80002,
        ),
    ]
    pd.DataFrame(rows).to_csv(redirected_jleaguecup_paths / '2025.csv')

    make_jleaguecup_csv(2025)

    outfile = redirected_jleaguecup_paths / '2025_allmatch_result-JLeagueCup.csv'
    assert outfile.exists()
    result = pd.read_csv(outfile, index_col=0)
    assert sorted(result['match_number'].tolist()) == [80001, 80002]


# --- JYouthCup (Ｊユースカップ) ----------------------------------------------------------


def test_classify_jyouthcup_stage() -> None:
    assert _classify_jyouthcup_stage('Ｊユースカップ １ｓｔラウンド１６') == ('1st', '16')
    assert _classify_jyouthcup_stage('Ｊユースカップ １ｓｔラウンド３') == ('1st', '3')
    assert _classify_jyouthcup_stage('Ｊユースカップ ２ｎｄラウンドＡ') == ('2nd', 'A')
    assert _classify_jyouthcup_stage('Ｊユースカップ ノックアウトラウンド') == ('KO', '')
    assert _classify_jyouthcup_stage('Ｊユースカップ Ｓｈｏｗｃａｓｅ Ｍａｔｃｈ') is None
    with pytest.raises(ValueError, match='謎の大会'):
        _classify_jyouthcup_stage('Ｊユースカップ 謎の大会')


def test_jyouthcup_round_sort_key() -> None:
    rounds = ['決勝', '3位決定戦', '準決勝', '準々決勝', 'ラウンド16', '2回戦', '10回戦', '1回戦']
    assert sorted(rounds, key=_jyouthcup_round_sort_key) == [
        '1回戦', '2回戦', '10回戦', 'ラウンド16', '準々決勝', '準決勝', '3位決定戦', '決勝']
    with pytest.raises(ValueError):
        _jyouthcup_round_sort_key('謎ラウンド')


def _jyouthcup_source_row(
    *, season: str, competition: str, section: str, match_date: str, home: str, away: str,
    score: str, match_card_id: object, start_time: str = '12:00', stadium: str = 'テストＳ',
) -> dict:
    return {
        'シーズン': season,
        '大会': competition,
        '節': section,
        '試合日': match_date,
        'K/O時刻': start_time,
        'ホーム': home,
        'スコア': score,
        'アウェイ': away,
        'スタジアム': stadium,
        '入場者数': 100,
        'インターネット中継・TV放送': '',
        'match_card_id': match_card_id,
    }


_KO = 'Ｊユースカップ ノックアウトラウンド'
_SHOWCASE = 'Ｊユースカップ Ｓｈｏｗｃａｓｅ Ｍａｔｃｈ'


def _write_frame50(base: Path, season: int | str, rows: list[dict]) -> None:
    pd.DataFrame(rows).to_csv(base / f'{season}_frame50.csv')


def test_make_jyouthcup_csv_knockout(redirected_jleaguecup_paths: Path) -> None:
    season = '2026Jユース'
    rows = [
        _jyouthcup_source_row(season=season, competition=_SHOWCASE, section=None,
                              match_date='26/04/01(水)', home='Ｘ', away='Ｙ',
                              score='1-0', match_card_id=1),
        _jyouthcup_source_row(season=season, competition=_KO, section='決勝',
                              match_date='26/07/20(月・祝)', home='川崎Ｆ', away='湘南',
                              score='2-1', match_card_id=33690),
        _jyouthcup_source_row(season=season, competition=_KO, section='１回戦',
                              match_date='26/05/09(土)', home='秋田', away='札幌',
                              score='1-1(PK2-4)', match_card_id=33601),
        _jyouthcup_source_row(season=season, competition=_KO, section='１回戦',
                              match_date='26/05/10(日)', home='甲', away='乙',
                              score='3-0(没収)', match_card_id=33602),
        _jyouthcup_source_row(season=season, competition=_KO, section='準決勝',
                              match_date='26/07/10(金)', home='丙', away='丁',
                              score='0-0', match_card_id=33680),
    ]
    _write_frame50(redirected_jleaguecup_paths, 2026, rows)

    make_jyouthcup_csv(1026)

    outfile = redirected_jleaguecup_paths / '2026_allmatch_result-JYouthCup_KO.csv'
    assert outfile.exists()
    assert not list(redirected_jleaguecup_paths.glob('*JYouthCup_1st.csv'))
    result = pd.read_csv(outfile, index_col=0, keep_default_na=False, dtype=str)
    assert list(result.columns) == [
        'match_date', 'section_no', 'match_index_in_section', 'start_time', 'stadium',
        'home_team', 'home_goal', 'away_goal', 'away_team', 'status', 'round',
        'home_pk_score', 'away_pk_score', 'match_number']
    assert len(result) == 4  # Showcase row dropped
    assert list(result.index) == ['0', '1', '2', '3']
    by_round = result.drop_duplicates('round').set_index('round')['section_no']
    assert by_round['1回戦'] == '-3'
    assert by_round['準決勝'] == '-2'
    assert by_round['決勝'] == '-1'

    final = result[result['round'] == '決勝'].iloc[0]
    assert final['match_date'] == '2026/07/20'
    assert final['match_number'] == '33690'

    pk = result[result['home_team'] == '秋田'].iloc[0]
    assert (pk['home_goal'], pk['away_goal']) == ('1', '1')
    assert (pk['home_pk_score'], pk['away_pk_score']) == ('2', '4')
    assert pk['match_index_in_section'] == '1'

    forfeit = result[result['home_team'] == '甲'].iloc[0]
    assert (forfeit['home_goal'], forfeit['away_goal']) == ('3', '0')
    assert forfeit['status'] == '試合終了'
    assert forfeit['home_pk_score'] == '' and forfeit['away_pk_score'] == ''
    assert forfeit['match_index_in_section'] == '2'


def test_make_jyouthcup_csv_group_stage(redirected_jleaguecup_paths: Path) -> None:
    season = '2026/27'
    g3 = 'Ｊユースカップ １ｓｔラウンド３'
    g16 = 'Ｊユースカップ １ｓｔラウンド１６'
    rows = [
        _jyouthcup_source_row(season=season, competition=g3, section='第２節',
                              match_date='26/10/02(金)', home='琉球', away='ＹＳ横浜',
                              score='2-4', match_card_id=35203),
        _jyouthcup_source_row(season=season, competition=g3, section='第１節',
                              match_date='26/09/20(日)', home='Ａ', away='Ｂ',
                              score='1-0', match_card_id=35201),
        _jyouthcup_source_row(season=season, competition=g3, section='第２節',
                              match_date='未定', home='Ｃ', away='Ｄ',
                              score='vs', match_card_id='', start_time='',
                              stadium='●未定●'),
        _jyouthcup_source_row(season=season, competition=g3, section='第２節',
                              match_date='25/11/03(月・祝)', home='Ｅ', away='Ｆ',
                              score='vs', match_card_id=''),
        _jyouthcup_source_row(season=season, competition=g16, section='第２節',
                              match_date='26/10/03(土)', home='Ｇ', away='Ｈ',
                              score='vs', match_card_id=''),
    ]
    _write_frame50(redirected_jleaguecup_paths, '26_27', rows)

    make_jyouthcup_csv(2026)

    outfile = redirected_jleaguecup_paths / '26-27_allmatch_result-JYouthCup_1st.csv'
    assert outfile.exists()
    result = pd.read_csv(outfile, index_col=0, keep_default_na=False, dtype=str)
    assert list(result.columns) == [
        'match_date', 'section_no', 'match_index_in_section', 'start_time', 'stadium',
        'home_team', 'home_goal', 'away_goal', 'away_team', 'status', 'group', 'match_number']
    assert list(result['group']) == ['3', '3', '3', '3', '16']
    assert list(result['section_no']) == ['2', '1', '2', '2', '2']

    # 第２節 of group 3: dated 2025/11/03, 2026/10/02, then 未定 last
    assert list(result['match_index_in_section']) == ['2', '1', '3', '1', '1']

    undecided = result[result['home_team'] == 'Ｃ'].iloc[0]
    assert undecided['match_date'] == '未定'
    assert undecided['stadium'] == '未定'
    assert undecided['start_time'] == ''
    assert undecided['status'] == 'ＶＳ'
    assert undecided['home_goal'] == '' and undecided['match_number'] == ''

    played = result[result['home_team'] == '琉球'].iloc[0]
    assert (played['home_goal'], played['away_goal'], played['match_number']) == ('2', '4', '35203')
    assert played['status'] == '試合終了'


def test_make_jyouthcup_csv_writes_one_file_per_stage(
        redirected_jleaguecup_paths: Path) -> None:
    season = '2026/27'
    rows = [
        _jyouthcup_source_row(season=season, competition='Ｊユースカップ １ｓｔラウンド１',
                              section='第１節', match_date='26/09/20(日)', home='Ａ', away='Ｂ',
                              score='1-0', match_card_id=1),
        _jyouthcup_source_row(season=season, competition=_KO, section='ラウンド16',
                              match_date='27/03/20(土)', home='Ｃ', away='Ｄ',
                              score='vs', match_card_id=''),
    ]
    _write_frame50(redirected_jleaguecup_paths, '26_27', rows)

    make_jyouthcup_csv(2026)

    assert (redirected_jleaguecup_paths / '26-27_allmatch_result-JYouthCup_1st.csv').exists()
    assert (redirected_jleaguecup_paths / '26-27_allmatch_result-JYouthCup_KO.csv').exists()


def test_make_jyouthcup_csv_unifies_team_spellings(redirected_jleaguecup_paths: Path) -> None:
    """26/27 lists 栃木SC once as 栃木ＳＣ; left alone, グループ2 would show five teams."""
    group2 = 'Ｊユースカップ １ｓｔラウンド２'
    rows = [
        _jyouthcup_source_row(season='2026/27', competition=group2, section='第１節',
                              match_date='未定', home='栃木ＳＣ', away='福島',
                              score='vs', match_card_id=''),
        _jyouthcup_source_row(season='2026/27', competition=group2, section='第３節',
                              match_date='未定', home='大宮', away='栃木SC',
                              score='vs', match_card_id=''),
    ]
    _write_frame50(redirected_jleaguecup_paths, '26_27', rows)

    make_jyouthcup_csv(2026)

    result = pd.read_csv(redirected_jleaguecup_paths / '26-27_allmatch_result-JYouthCup_1st.csv',
                         index_col=0)
    teams = set(result['home_team']) | set(result['away_team'])
    assert teams == {'栃木SC', '福島', '大宮'}


def test_make_jyouthcup_csv_stamps_only_changed_files(
        redirected_jleaguecup_paths: Path) -> None:
    """The league view shows csv_timestamp.csv, so a changed CSV is stamped; a rerun
    on unchanged input must touch neither file (the daily job commits any diff)."""
    rows = [
        _jyouthcup_source_row(season='2026/27', competition='Ｊユースカップ １ｓｔラウンド１',
                              section='第１節', match_date='26/09/20(日)', home='Ａ', away='Ｂ',
                              score='vs', match_card_id=''),
    ]
    _write_frame50(redirected_jleaguecup_paths, '26_27', rows)
    outfile = redirected_jleaguecup_paths / '26-27_allmatch_result-JYouthCup_1st.csv'
    stamp_file = redirected_jleaguecup_paths / 'csv_timestamp.csv'

    make_jyouthcup_csv(2026)
    stamps = pd.read_csv(stamp_file, index_col=0)
    assert stamps.index.tolist() == [str(outfile)]
    first_stamp = stamp_file.read_text(encoding='utf-8')

    make_jyouthcup_csv(2026)
    assert stamp_file.read_text(encoding='utf-8') == first_stamp

    rows[0]['スコア'] = '2-1'
    _write_frame50(redirected_jleaguecup_paths, '26_27', rows)
    make_jyouthcup_csv(2026)
    assert stamp_file.read_text(encoding='utf-8') != first_stamp
    assert pd.read_csv(outfile, index_col=0)['status'].tolist() == ['試合終了']


def test_make_jyouthcup_csv_unknown_competition_raises(
        redirected_jleaguecup_paths: Path) -> None:
    rows = [
        _jyouthcup_source_row(season='2026/27', competition='Ｊユースカップ 謎の大会',
                              section='第１節', match_date='26/09/20(日)', home='Ａ', away='Ｂ',
                              score='1-0', match_card_id=1),
    ]
    _write_frame50(redirected_jleaguecup_paths, '26_27', rows)

    with pytest.raises(ValueError, match='謎の大会'):
        make_jyouthcup_csv(2026)


def test_make_jyouthcup_csv_missing_input_is_noop(
        redirected_jleaguecup_paths: Path) -> None:
    make_jyouthcup_csv(2026)
    assert not list(redirected_jleaguecup_paths.glob('*JYouthCup*'))


def _u21_rows(*rows) -> pd.DataFrame:
    """(大会, 節, ホーム, スコア, アウェイ) rows as the data site lists them."""
    return pd.DataFrame([{
        'シーズン': '2026/27', '大会': f'U-21 Ｊリーグ {name}', '節': section,
        '試合日': f'26/11/{i + 1:02d}(日)', 'K/O時刻': '14:00', 'ホーム': f'U-21{home}',
        'スコア': score, 'アウェイ': f'U-21{away}', 'スタジアム': '●未定●',
        'match_card_id': 35000 + i if score != 'vs' else None,
    } for i, (name, section, home, score, away) in enumerate(rows)])


def test_u21_interleague_match_is_one_row_with_both_sides(redirected_jleaguecup_paths) -> None:
    _u21_rows(('東西リーグラウンドEAST', '第１節第１日', '東京Ｖ', '0-3', 'FC東京'),
              ('東西リーグラウンドWEST', '第１節第２日', '神戸', '4-0', '長崎'),
              ('交流戦ラウンド', '第１節第１日', '神戸', '1-0', '東京Ｖ'),
              ('東西リーグラウンドEAST', '第１０節第１日', 'FC東京', 'vs', '東京Ｖ'),
              ).to_csv(redirected_jleaguecup_paths / '26_27_frame40.csv')

    make_u21_csv(2026)

    result = pd.read_csv(redirected_jleaguecup_paths / '26-27_allmatch_result-U21_League.csv',
                         index_col=0, dtype=str, keep_default_na=False)
    assert list(result['home_team']) == ['東京Ｖ', '神戸', '神戸', 'FC東京']
    assert list(result['group']) == ['EAST', 'WEST', 'WEST', 'EAST']
    assert list(result['away_group']) == ['', '', 'EAST', '']
    assert list(result['section_no']) == ['1', '1', '1', '10']
    assert list(result['round']) == ['東西リーグラウンド', '東西リーグラウンド',
                                     '交流戦ラウンド', '東西リーグラウンド']
    assert list(result['status']) == ['試合終了', '試合終了', '試合終了', 'ＶＳ']
    assert list(result['match_number']) == ['35000', '35001', '35002', '']
    assert set(result['stadium']) == {'未定'}


@pytest.mark.parametrize(('row', 'reason'), [
    (('新ラウンド', '第１節第１日', '神戸', '1-0', '長崎'), 'Unexpected'),
    (('交流戦ラウンド', '第１節第１日', '神戸', '1-0', '鹿島'), 'does not appear'),
    (('東西リーグラウンドEAST', '第２節第１日', '神戸', '1-0', '長崎'), 'both EAST and WEST'),
])
def test_u21_rows_that_cannot_be_placed_fail_loudly(redirected_jleaguecup_paths, row, reason) -> None:
    _u21_rows(('東西リーグラウンドWEST', '第１節第１日', '神戸', '4-0', '長崎'), row,
              ).to_csv(redirected_jleaguecup_paths / '26_27_frame40.csv')
    with pytest.raises(ValueError, match=reason):
        make_u21_csv(2026)


# Two clubs a side are enough for the semi-finals; the rest pad the ranks down to 5th.
_U21_EAST = ['浦和', 'FC東京', '東京Ｖ', '川崎Ｆ', '清水', '磐田']
_U21_WEST = ['名古屋', 'Ｇ大阪', '神戸', '岡山', '長崎']


def _u21_season(*playoff) -> pd.DataFrame:
    """A finished league in which each club ranks where it is listed above, plus play-off rows."""
    league = [(f'東西リーグラウンド{side}', '第１節第１日', club, f'{len(clubs) - i}-0', clubs[-1])
              for side, clubs in (('EAST', _U21_EAST), ('WEST', _U21_WEST))
              for i, club in enumerate(clubs[:-1])]
    rows = _u21_rows(*league, *[('プレーオフラウンド', *row[:4]) for row in playoff])
    for i, (*_, match_date, note) in enumerate(playoff, start=len(league)):
        rows.loc[i, ['試合日', 'インターネット中継・TV放送']] = [match_date, note]
    for column in ('ホーム', 'アウェイ'):
        rows[column] = rows[column].replace('U-21未定', '未定')
    return rows


def _u21_playoff_csv(tmp_path: Path, *playoff) -> pd.DataFrame:
    _u21_season(*playoff).to_csv(tmp_path / '26_27_frame40.csv')
    make_u21_csv(2026)
    return pd.read_csv(tmp_path / '26-27_allmatch_result-U21_PO.csv',
                       index_col=0, dtype=str, keep_default_na=False)


# What the site lists before the pairings are known: a row per possible host.
_U21_HOSTS = [('第１節第１日', club, 'vs', '未定', '27/04/03(土)', '対戦カードは準決勝も含め後日決定')
              for club in _U21_EAST] + \
             [('第２節第２日', club, 'vs', '未定', '27/04/11(日)', '対戦カードは準決勝も含め後日決定')
              for club in _U21_WEST]
_U21_FINALS = [('第３節第２日', '未定', 'vs', '未定', '27/04/18(日)', 'ＤＡＺＮ　※決勝'),
               ('第３節第１日', '未定', 'vs', '未定', '27/04/17(土)', 'ＤＡＺＮ　※３位決定戦')]


def _fixtures(result: pd.DataFrame, *rounds: str) -> list[tuple[str, ...]]:
    chosen = result[result['round'].isin(rounds)] if rounds else result
    return list(chosen[['round', 'leg', 'match_date', 'home_team', 'away_team']]
                .itertuples(index=False, name=None))


def test_u21_playoff_shows_regulation_slots_until_pairings_are_announced(
        redirected_jleaguecup_paths) -> None:
    result = _u21_playoff_csv(redirected_jleaguecup_paths, *_U21_HOSTS, *_U21_FINALS)

    # Eleven possible hosts are not eleven matches.
    assert _fixtures(result) == [
        ('準決勝', '', '2027/04/03', 'EAST 1位', 'WEST 2位'),
        ('5位決定戦', '1', '2027/04/03', 'EAST 3位', 'WEST 3位'),
        ('7位決定戦', '1', '2027/04/03', 'EAST 4位', 'WEST 4位'),
        ('9位決定戦', '1', '2027/04/03', 'EAST 5位', 'WEST 5位'),
        ('準決勝', '', '2027/04/11', 'WEST 1位', 'EAST 2位'),
        ('5位決定戦', '2', '2027/04/11', 'WEST 3位', 'EAST 3位'),
        ('7位決定戦', '2', '2027/04/11', 'WEST 4位', 'EAST 4位'),
        ('9位決定戦', '2', '2027/04/11', 'WEST 5位', 'EAST 5位'),
        ('3位決定戦', '', '2027/04/17', '準決勝1の敗者', '準決勝2の敗者'),
        ('決勝', '', '2027/04/18', '準決勝1の勝者', '準決勝2の勝者'),
    ]
    assert set(result['status']) == {'ＶＳ'}
    legs = result[result['round'] == '5位決定戦']
    assert legs['match_index_in_section'].nunique() == 1


def test_u21_playoff_takes_clubs_and_results_from_the_site(redirected_jleaguecup_paths) -> None:
    first_semi = ('第１節第２日', '浦和', '1-1(PK4-5)', 'Ｇ大阪', '27/04/04(日)', 'ＤＡＺＮ')
    # The hosts' rows suggest the second week, but the site has the last word.
    second_semi = ('第１節第２日', '名古屋', 'vs', 'FC東京', '27/04/04(日)', 'ＤＡＺＮ')
    # Only the first leg of the 5th-place tie is up, so the second keeps the opening date
    # of its week; the unused hosts are still listed.
    leg = ('第１節第１日', '東京Ｖ', '2-0', '神戸', '27/04/03(土)', 'ＤＡＺＮ')
    result = _u21_playoff_csv(redirected_jleaguecup_paths, first_semi, second_semi, leg,
                              *_U21_HOSTS, *_U21_FINALS)
    assert _fixtures(result, '準決勝', '5位決定戦', '3位決定戦', '決勝') == [
        ('5位決定戦', '1', '2027/04/03', '東京Ｖ', '神戸'),
        ('準決勝', '', '2027/04/04', '浦和', 'Ｇ大阪'),
        ('準決勝', '', '2027/04/04', '名古屋', 'FC東京'),
        ('5位決定戦', '2', '2027/04/11', '神戸', '東京Ｖ'),
        ('3位決定戦', '', '2027/04/17', '浦和', '準決勝2の敗者'),
        ('決勝', '', '2027/04/18', 'Ｇ大阪', '準決勝2の勝者'),
    ]
    semi = result[result['home_team'] == '浦和'].iloc[0]
    assert (semi['home_pk_score'], semi['away_pk_score'], semi['status']) == ('4', '5', '試合終了')

    # The finals are told apart by who is in them, whichever side the site calls home.
    result = _u21_playoff_csv(
        redirected_jleaguecup_paths, first_semi, (*second_semi[:2], '3-0', *second_semi[3:]), leg,
        *_U21_HOSTS,
        ('第３節第１日', '名古屋', '2-1', 'Ｇ大阪', '27/04/17(土)', 'ＤＡＺＮ'),
        ('第３節第１日', '浦和', 'vs', 'FC東京', '27/04/17(土)', 'ＤＡＺＮ'))
    assert _fixtures(result, '3位決定戦', '決勝') == [
        ('決勝', '', '2027/04/17', '名古屋', 'Ｇ大阪'),
        ('3位決定戦', '', '2027/04/17', '浦和', 'FC東京'),
    ]


def test_u21_playoff_fixture_that_contradicts_the_standings_fails(redirected_jleaguecup_paths) -> None:
    with pytest.raises(ValueError, match='fits no tie'):
        _u21_playoff_csv(redirected_jleaguecup_paths, *_U21_HOSTS, *_U21_FINALS,
                         ('第１節第１日', '浦和', 'vs', '神戸', '27/04/03(土)', 'ＤＡＺＮ'))
    # The league table is published all the same.
    assert (redirected_jleaguecup_paths / '26-27_allmatch_result-U21_League.csv').exists()
