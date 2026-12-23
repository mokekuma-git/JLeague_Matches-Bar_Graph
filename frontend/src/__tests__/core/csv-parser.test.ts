import { describe, test, expect } from 'vitest';
import { parseCsvResults } from '../../core/csv-parser';
import { calculateTeamStats } from '../../ranking/stats-calculator';
import type { RawMatchRow } from '../../types/match';

/** Minimal RawMatchRow factory. */
function makeRow(overrides: Partial<RawMatchRow> = {}): RawMatchRow {
  return {
    match_date: '2025-03-15',
    section_no: '1',
    match_index_in_section: '1',
    start_time: '15:00',
    stadium: 'TestStadium',
    home_team: 'TeamA',
    home_goal: '2',
    away_goal: '1',
    away_team: 'TeamB',
    status: '試合終了',
    ...overrides,
  };
}

const BASE_FIELDS = [
  'match_date', 'section_no', 'match_index_in_section', 'start_time',
  'stadium', 'home_team', 'home_goal', 'away_goal', 'away_team', 'status',
];

describe('parseCsvResults', () => {
  describe('interleague matches', () => {
    test('enters each side in its own group and leaves the opponent out of the other', () => {
      const rows = [
        makeRow({ group: 'EAST', away_group: 'WEST' }),
        makeRow({ away_team: 'TeamC', group: 'EAST', away_group: '' }),
      ];
      const result = parseCsvResults(rows, [...BASE_FIELDS, 'group', 'away_group'], []);
      expect(Object.keys(result.EAST)).toEqual(['TeamA', 'TeamC']);
      expect(Object.keys(result.WEST)).toEqual(['TeamB']);
      expect(result.EAST.TeamA.df.map(match => match.opponent)).toEqual(['TeamB', 'TeamC']);
      expect(result.WEST.TeamB.df).toMatchObject([{ opponent: 'TeamA', is_home: false, point: 0 }]);
    });
  });

  describe('team renaming', () => {
    test('merges aliases and canonical names across matches and pre-populated teams', () => {
      const rows = [
        makeRow({ home_team: 'AliasA' }),
        makeRow({ home_team: 'TeamB', away_team: 'TeamA', home_goal: '0', away_goal: '1' }),
      ];
      const originalRows = rows.map(row => ({ ...row }));
      const teamList = ['AliasA', 'TeamA', 'AliasC', 'TeamB'];
      const result = parseCsvResults(
        rows, BASE_FIELDS, teamList, 'DefaultGroup', 'standard', undefined,
        { AliasA: 'TeamA', AliasC: 'TeamC' },
      );
      const teams = result.DefaultGroup;

      expect(Object.keys(teams)).toEqual(['TeamA', 'TeamC', 'TeamB']);
      expect(teams.TeamA.df).toHaveLength(2);
      expect(teams.TeamB.df).toHaveLength(2);
      expect(teams.TeamC.df).toHaveLength(0);
      expect(teams.TeamA.df.map(match => match.opponent)).toEqual(['TeamB', 'TeamB']);
      expect(teams.TeamB.df.map(match => match.opponent)).toEqual(['TeamA', 'TeamA']);
      calculateTeamStats(teams.TeamA, '2025/12/31', 'section_no');
      expect(teams.TeamA.latestStats.point).toBe(6);
      expect(teams.TeamA.latestStats.resultCounts.win).toBe(2);
      expect(rows).toEqual(originalRows);
      expect(teamList).toEqual(['AliasA', 'TeamA', 'AliasC', 'TeamB']);
    });

    test('applies the configured replacement once to both sides of each match', () => {
      const result = parseCsvResults(
        [makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup', 'standard', undefined,
        { TeamA: 'TeamB', TeamB: 'TeamC' },
      );

      expect(Object.keys(result.DefaultGroup)).toEqual(['TeamB', 'TeamC']);
      expect(result.DefaultGroup.TeamB.df[0].opponent).toBe('TeamC');
      expect(result.DefaultGroup.TeamC.df[0].opponent).toBe('TeamB');
    });
  });

  describe('basic structure', () => {
    test('creates one TeamMatch per team from a single row', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df).toHaveLength(1);
      expect(result['DefaultGroup']['TeamB'].df).toHaveLength(1);
    });

    test('home team match has is_home=true, away team has is_home=false', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].is_home).toBe(true);
      expect(result['DefaultGroup']['TeamB'].df[0].is_home).toBe(false);
    });

    test('opponents are set correctly (cross-reference)', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].opponent).toBe('TeamB');
      expect(result['DefaultGroup']['TeamB'].df[0].opponent).toBe('TeamA');
    });

    test('goal_get and goal_lose are swapped for away team', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      const homeMatch = result['DefaultGroup']['TeamA'].df[0];
      const awayMatch = result['DefaultGroup']['TeamB'].df[0];
      expect(homeMatch.goal_get).toBe(2);
      expect(homeMatch.goal_lose).toBe(1);
      expect(awayMatch.goal_get).toBe(1);
      expect(awayMatch.goal_lose).toBe(2);
    });

    test('points are computed correctly (win=3, loss=0)', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].point).toBe(3); // home wins 2-1
      expect(result['DefaultGroup']['TeamB'].df[0].point).toBe(0); // away loses
    });

    test('match_date is normalised to YYYY/MM/DD', () => {
      // makeRow sets match_date='2025-03-15' (ISO format); parseCsvResults should normalise it.
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].match_date).toBe('2025/03/15');
    });

    test('pre-populated team entries exist even without matching rows', () => {
      // TeamC appears in teamList but not in the CSV row.
      const result = parseCsvResults(
        [makeRow()], BASE_FIELDS, ['TeamA', 'TeamB', 'TeamC'], 'DefaultGroup',
      );
      expect(result['DefaultGroup']['TeamC']).toBeDefined();
      expect(result['DefaultGroup']['TeamC'].df).toHaveLength(0);
    });
  });

  describe('has_result flag', () => {
    test('has_result=true when both goals are present', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].has_result).toBe(true);
    });

    test('has_result=false when goals are empty', () => {
      const row = makeRow({ home_goal: '', away_goal: '', status: 'ＶＳ' });
      const result = parseCsvResults([row], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].has_result).toBe(false);
    });
  });

  describe('live match detection', () => {
    test('live=true when status contains "速報中"', () => {
      const row = makeRow({ status: '速報中' });
      const result = parseCsvResults([row], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].live).toBe(true);
    });

    test('"速報中" is stripped from the displayed status string', () => {
      const row = makeRow({ status: '前半速報中' });
      const result = parseCsvResults([row], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].status).toBe('前半');
      expect(result['DefaultGroup']['TeamA'].df[0].live).toBe(true);
    });

    test('"ＶＳ" status → displayed as "開始前"', () => {
      const row = makeRow({ home_goal: '', away_goal: '', status: 'ＶＳ' });
      const result = parseCsvResults([row], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].status).toBe('開始前');
      expect(result['DefaultGroup']['TeamA'].df[0].live).toBe(false);
    });
  });

  describe('PK shootout', () => {
    test('PK scores are parsed as integers', () => {
      const fields = [...BASE_FIELDS, 'home_pk_score', 'away_pk_score'];
      const row = makeRow({ home_goal: '1', away_goal: '1', home_pk_score: '5', away_pk_score: '4' });
      const result = parseCsvResults([row], fields, ['TeamA', 'TeamB'], 'DefaultGroup');
      const homeMatch = result['DefaultGroup']['TeamA'].df[0];
      expect(homeMatch.pk_get).toBe(5);
      expect(homeMatch.pk_lose).toBe(4);
    });

    test('PK win/loss points depend on point system (standard: 0/0, pk-win2-loss1: 2/1)', () => {
      const fields = [...BASE_FIELDS, 'home_pk_score', 'away_pk_score'];
      const row = makeRow({ home_goal: '1', away_goal: '1', home_pk_score: '5', away_pk_score: '4' });
      // standard: pk_win=0, pk_loss=0 (no PK in modern J-League)
      const std = parseCsvResults([row], fields, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(std['DefaultGroup']['TeamA'].df[0].point).toBe(0); // PK win under standard
      expect(std['DefaultGroup']['TeamB'].df[0].point).toBe(0); // PK loss under standard
      // pk-win2-loss1: pk_win=2, pk_loss=1 (2026 special)
      const pk21 = parseCsvResults([row], fields, ['TeamA', 'TeamB'], 'DefaultGroup', 'pk-win2-loss1');
      expect(pk21['DefaultGroup']['TeamA'].df[0].point).toBe(2); // PK win
      expect(pk21['DefaultGroup']['TeamB'].df[0].point).toBe(1); // PK loss
    });

    test('pk_get/pk_lose are null when no PK column', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].pk_get).toBeNull();
      expect(result['DefaultGroup']['TeamA'].df[0].pk_lose).toBeNull();
    });
  });

  describe('group handling', () => {
    test('defaultGroup is used when CSV has no group column', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'East');
      expect(Object.keys(result)).toEqual(['East']);
    });

    test('string "null" as defaultGroup is treated as "DefaultGroup"', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'null');
      expect(Object.keys(result)).toEqual(['DefaultGroup']);
    });

    test('group column in CSV overrides defaultGroup', () => {
      const fields = [...BASE_FIELDS, 'group'];
      const rows = [
        makeRow({ group: 'EAST', home_team: 'TeamA', away_team: 'TeamB' }),
        makeRow({ group: 'WEST', home_team: 'TeamC', away_team: 'TeamD' }),
      ];
      const result = parseCsvResults(rows, fields, [], null);
      expect(Object.keys(result).sort()).toEqual(['EAST', 'WEST']);
      expect(result['EAST']['TeamA'].df).toHaveLength(1);
      expect(result['WEST']['TeamC'].df).toHaveLength(1);
    });
  });

  describe('extra-time score columns', () => {
    test('score_ex values are parsed as integers when columns present', () => {
      const fields = [...BASE_FIELDS, 'home_score_ex', 'away_score_ex'];
      const row = makeRow({ home_score_ex: '2', away_score_ex: '1' } as Partial<RawMatchRow>);
      const result = parseCsvResults([row], fields, ['TeamA', 'TeamB'], 'DefaultGroup');
      const homeMatch = result['DefaultGroup']['TeamA'].df[0];
      const awayMatch = result['DefaultGroup']['TeamB'].df[0];
      expect(homeMatch.score_ex_get).toBe(2);
      expect(homeMatch.score_ex_lose).toBe(1);
      expect(awayMatch.score_ex_get).toBe(1);
      expect(awayMatch.score_ex_lose).toBe(2);
    });

    test('score_ex values are null when columns absent', () => {
      const result = parseCsvResults([makeRow()], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].score_ex_get).toBeNull();
      expect(result['DefaultGroup']['TeamA'].df[0].score_ex_lose).toBeNull();
    });

    test('score_ex values are null when column exists but value is empty', () => {
      const fields = [...BASE_FIELDS, 'home_score_ex', 'away_score_ex'];
      const row = makeRow({ home_score_ex: '', away_score_ex: '' } as Partial<RawMatchRow>);
      const result = parseCsvResults([row], fields, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].score_ex_get).toBeNull();
      expect(result['DefaultGroup']['TeamA'].df[0].score_ex_lose).toBeNull();
    });
  });

  describe('missing status column', () => {
    test('missing status falls back to goal-based detection', () => {
      const fields = BASE_FIELDS.filter(f => f !== 'status');
      const row = makeRow({ status: undefined as unknown as string });
      const result = parseCsvResults([row], fields, ['TeamA', 'TeamB'], 'DefaultGroup');
      // With goals present, fallback should produce '試合終了'
      expect(result['DefaultGroup']['TeamA'].df[0].status).toBe('試合終了');
    });
  });

  describe('section_no semantics', () => {
    test('negative tournament section_no is parsed as-is', () => {
      const row = makeRow({ section_no: '-3' });
      const result = parseCsvResults([row], BASE_FIELDS, ['TeamA', 'TeamB'], 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df[0].section_no).toBe(-3);
    });
  });

  // Integration: parseCsvResults + calculateTeamStats on a full 3-team round-robin.
  // Rows: A 2-1 B (s1), A 1-1 C (s2), B 0-1 C (s3)
  // Expected totals (all games before targetDate):
  //   TeamA: W1 D1 → pt=4, goal_get=3, goal_diff=1
  //   TeamB: L2    → pt=0, goal_get=1, goal_diff=-2
  //   TeamC: W1 D1 → pt=4, goal_get=2, goal_diff=1
  describe('round-robin integration (parseCsvResults + calculateTeamStats)', () => {
    const rows = [
      makeRow({ section_no: '1', match_date: '2025-03-01', home_team: 'TeamA', away_team: 'TeamB', home_goal: '2', away_goal: '1', status: '試合終了' }),
      makeRow({ section_no: '2', match_date: '2025-03-08', home_team: 'TeamA', away_team: 'TeamC', home_goal: '1', away_goal: '1', status: '試合終了' }),
      makeRow({ section_no: '3', match_date: '2025-03-15', home_team: 'TeamB', away_team: 'TeamC', home_goal: '0', away_goal: '1', status: '試合終了' }),
    ];
    const teamList = ['TeamA', 'TeamB', 'TeamC'];
    const TARGET = '2025/12/31';

    test('each team receives exactly 2 matches', () => {
      const result = parseCsvResults(rows, BASE_FIELDS, teamList, 'DefaultGroup');
      expect(result['DefaultGroup']['TeamA'].df).toHaveLength(2);
      expect(result['DefaultGroup']['TeamB'].df).toHaveLength(2);
      expect(result['DefaultGroup']['TeamC'].df).toHaveLength(2);
    });

    test('TeamA accumulates W1 D1: point=4, goal_get=3, goal_diff=1', () => {
      const result = parseCsvResults(rows, BASE_FIELDS, teamList, 'DefaultGroup');
      const td = result['DefaultGroup']['TeamA'];
      calculateTeamStats(td, TARGET, 'section_no');
      expect(td.latestStats.point).toBe(4);
      expect(td.latestStats.resultCounts.win).toBe(1);
      expect(td.latestStats.resultCounts.draw).toBe(1);
      expect(td.latestStats.goal_get).toBe(3);
      expect(td.latestStats.goal_diff).toBe(1);
    });

    test('TeamB accumulates L2: point=0, goal_get=1, goal_diff=-2', () => {
      const result = parseCsvResults(rows, BASE_FIELDS, teamList, 'DefaultGroup');
      const td = result['DefaultGroup']['TeamB'];
      calculateTeamStats(td, TARGET, 'section_no');
      expect(td.latestStats.point).toBe(0);
      expect(td.latestStats.resultCounts.loss).toBe(2);
      expect(td.latestStats.goal_get).toBe(1);
      expect(td.latestStats.goal_diff).toBe(-2);
    });

    test('TeamC accumulates W1 D1: point=4, goal_get=2, goal_diff=1', () => {
      const result = parseCsvResults(rows, BASE_FIELDS, teamList, 'DefaultGroup');
      const td = result['DefaultGroup']['TeamC'];
      calculateTeamStats(td, TARGET, 'section_no');
      expect(td.latestStats.point).toBe(4);
      expect(td.latestStats.resultCounts.win).toBe(1);
      expect(td.latestStats.resultCounts.draw).toBe(1);
      expect(td.latestStats.goal_get).toBe(2);
      expect(td.latestStats.goal_diff).toBe(1);
    });
  });

});
