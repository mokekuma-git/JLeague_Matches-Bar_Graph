import { afterEach, describe, expect, test, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import yaml from 'js-yaml';
import { buildBracket, maskBracketForDate } from '../../bracket/bracket-data';
import { deriveTiesFromMatchIndex } from '../../bracket/bracket-reference-graph';
import type { RawMatchRow } from '../../types/match';
import type { BracketBlock, SeasonMap } from '../../types/season';

const seasonMap = yaml.load(readFileSync(
  new URL('../../../../docs/yaml/season_map.yaml', import.meta.url), 'utf8',
)) as SeasonMap;
const comp = seasonMap.jleague.competitions.U21_PO;
const blocks = comp.seasons['26-27'].bracket_blocks!;

type Match = [round: string, section: number, index: number, leg: string, date: string,
  home: string, away: string, score?: string, pk?: string];

function toRow([round, section, index, leg, date, home, away, score = '-', pk = '-']: Match): RawMatchRow {
  const [homeGoal, awayGoal] = score.split('-');
  const [homePk, awayPk] = pk.split('-');
  return {
    match_date: `2027/04/${date}`, section_no: String(section), match_index_in_section: String(index),
    start_time: '', stadium: '未定', home_team: home, away_team: away, home_goal: homeGoal, away_goal: awayGoal,
    status: homeGoal ? '試合終了' : 'ＶＳ', round, leg, home_pk_score: homePk, away_pk_score: awayPk,
  };
}

// The published CSV before and after the pairings are announced.
const SLOTS: Match[] = [
  ['準決勝', -2, 1, '', '03', 'EAST 1位', 'WEST 2位'],
  ['5位決定戦', -1, 3, '1', '03', 'EAST 3位', 'WEST 3位'],
  ['準決勝', -2, 2, '', '10', 'WEST 1位', 'EAST 2位'],
  ['5位決定戦', -1, 3, '2', '10', 'WEST 3位', 'EAST 3位'],
  ['決勝', -1, 1, '', '17', '準決勝1の勝者', '準決勝2の勝者'],
  ['3位決定戦', -1, 2, '', '17', '準決勝1の敗者', '準決勝2の敗者'],
];
const PLAYED: Match[] = [
  ['準決勝', -2, 1, '', '03', 'FC東京', 'Ｇ大阪', '1-1', '4-5'],
  ['5位決定戦', -1, 3, '1', '03', '東京Ｖ', '名古屋', '2-0'],
  ['準決勝', -2, 2, '', '10', '神戸', '川崎Ｆ', '3-0'],
  ['5位決定戦', -1, 3, '2', '10', '名古屋', '東京Ｖ', '2-0', '4-3'],
  // The site may call either finalist the home side.
  ['決勝', -1, 1, '', '17', '神戸', 'Ｇ大阪', '2-1'],
  ['3位決定戦', -1, 2, '', '17', 'FC東京', '川崎Ｆ', '0-1'],
];

function build(label: string, matches: Match[]) {
  const block = blocks.find(b => b.label === label) as BracketBlock;
  const rows = matches.map(toRow).filter(row => block.round_filter!.includes(row.round!));
  return buildBracket(rows, block.bracket_order!, comp.aggregate_tiebreak_order,
    undefined, block.bracket_topology, block.topology_source);
}

describe('2026/27 U-21 J.League playoff round', () => {
  afterEach(() => { vi.restoreAllMocks(); });

  test('shows the slots and dates while no club is known', () => {
    const final = build('準決勝・決勝', SLOTS);
    expect(final).toMatchObject({
      round: '決勝', matchDate: '2027/04/17', homeTeam: '準決勝1の勝者', awayTeam: '準決勝2の勝者', winner: null,
      children: [{ homeTeam: 'EAST 1位', awayTeam: 'WEST 2位' }, { homeTeam: 'WEST 1位', awayTeam: 'EAST 2位' }],
    });
    expect(build('5位決定戦', SLOTS)).toMatchObject({
      homeTeam: 'EAST 3位', awayTeam: 'WEST 3位', legs: [{ leg: '1' }, { leg: '2' }],
    });
  });

  test('takes the clubs from the CSV without a change to season_map', () => {
    const final = build('準決勝・決勝', PLAYED);
    expect(final.children).toMatchObject([
      { homeTeam: 'FC東京', awayTeam: 'Ｇ大阪', winner: 'Ｇ大阪', decidedBy: 'penalties' },
      { homeTeam: '神戸', awayTeam: '川崎Ｆ', winner: '神戸' },
    ]);
    // The upper finalist stays on top of the bracket although the CSV lists it away.
    expect(final).toMatchObject({ homeTeam: 'Ｇ大阪', homeGoal: 1, awayTeam: '神戸', awayGoal: 2, winner: '神戸' });
    expect(build('3位決定戦', PLAYED)).toMatchObject({ homeTeam: 'FC東京', winner: '川崎Ｆ' });
    expect(build('5位決定戦', PLAYED)).toMatchObject({
      homeTeam: '東京Ｖ', homeGoal: 2, awayTeam: '名古屋', awayGoal: 2, winner: '名古屋', decidedBy: 'aggregate_penalties',
    });
  });

  test('does not reveal the finalists on an earlier date', () => {
    expect(maskBracketForDate(build('準決勝・決勝', PLAYED), '2027/04/03'))
      .toMatchObject({ homeTeam: 'Ｇ大阪', awayTeam: null, winner: null });
  });

  test('every block links by position', () => {
    expect(blocks.map(block => block.label))
      .toEqual(['準決勝・決勝', '3位決定戦', '5位決定戦', '7位決定戦', '9位決定戦']);
    expect(blocks.every(block => block.topology_source === 'match_index')).toBe(true);
  });

  test('rows that do not form a bracket are reported', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(deriveTiesFromMatchIndex([])).toBeNull();
    // Two semi-finals without a final.
    const root = build('準決勝・決勝', SLOTS.filter(([round]) => round !== '決勝'));
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('match_index'));
    expect(root.children).toMatchObject([{ homeTeam: 'EAST 1位' }, { homeTeam: 'WEST 1位' }]);
  });
});
