import { describe, expect, test } from 'vitest';
import { readFileSync } from 'node:fs';
import yaml from 'js-yaml';
import Papa from 'papaparse';
import { resolveLeagueSeasonInfo } from '../../config/season-map';
import { parseCsvResults } from '../../core/csv-parser';
import { prepareRenderData } from '../../core/prepare-render';
import { makeRankData } from '../../ranking/rank-table';
import type { RawMatchRow } from '../../types/match';
import type { SeasonMap } from '../../types/season';

const seasonMap = yaml.load(readFileSync(
  new URL('../../../../docs/yaml/season_map.yaml', import.meta.url), 'utf8',
)) as SeasonMap;
const csv = Papa.parse<RawMatchRow>(readFileSync(
  new URL('../../../../docs/csv/26-27_allmatch_result-U21_League.csv', import.meta.url), 'utf8',
), { header: true, skipEmptyLines: true });

// Published tables on 2026-12-20, when every club had played ten matches:
// https://soccer.yahoo.co.jp/jleague/category/u21/standings
// [club, points, win, draw, loss, goals for, goals against]
const published = {
  EAST: [
    ['FC東京', 20, 6, 2, 2, 22, 8], ['川崎Ｆ', 19, 6, 1, 3, 23, 9], ['東京Ｖ', 19, 6, 1, 3, 24, 24],
    ['浦和', 15, 5, 0, 5, 15, 17], ['清水', 9, 3, 0, 7, 14, 28], ['磐田', 7, 2, 1, 7, 11, 19],
  ],
  WEST: [
    ['神戸', 24, 8, 0, 2, 19, 8], ['Ｇ大阪', 20, 6, 2, 2, 18, 8], ['名古屋', 13, 4, 1, 5, 17, 21],
    ['岡山', 8, 2, 2, 6, 16, 21], ['長崎', 6, 2, 0, 8, 9, 25],
  ],
};

const comp = seasonMap.jleague.competitions.U21_League;
const info = resolveLeagueSeasonInfo(seasonMap.jleague, comp, comp.seasons['26-27']);

function standings(targetDate = '2026/12/20') {
  const teamMap = parseCsvResults(csv.data, csv.meta.fields!, info.teams);
  return Object.fromEntries(info.shownGroups!.map(group => [group, prepareRenderData({
    groupData: teamMap[group], seasonInfo: info, targetDate,
    sortKey: 'disp_point', matchSortKey: 'match_date',
  })]));
}

describe('U-21 J.League 2026/27', () => {
  test('counts interleague matches in each club\'s own table, as published', () => {
    for (const [group, { groupData, sortedTeams }] of Object.entries(standings())) {
      const rows = sortedTeams.map((team) => {
        const s = groupData[team].displayStats;
        return [team, s.point, s.resultCounts.win, s.resultCounts.draw, s.resultCounts.loss, s.goal_get,
          s.goal_get - s.goal_diff];
      });
      expect(rows).toEqual(published[group as keyof typeof published]);
    }
  });

  test('gives every club its full fixture list and no foreign club a column', () => {
    const { EAST, WEST } = standings();
    expect(EAST.sortedTeams).toHaveLength(6);
    expect(WEST.sortedTeams).toHaveLength(5);
    expect(EAST.sortedTeams.map(team => EAST.groupData[team].df.length)).toEqual(Array(6).fill(15));
    expect(WEST.sortedTeams.map(team => WEST.groupData[team].df.length)).toEqual(Array(5).fill(14));
  });

  test('judges the title race while interleague matches are still to be played', () => {
    const { groupData, sortedTeams } = standings('2026/11/15').WEST;
    const rows = makeRankData(groupData, sortedTeams, info, true);
    // An interleague opponent has no row in this table, so it must not be looked up.
    expect(rows.map(row => row.all_game + row.future_game)).toEqual(Array(5).fill(14));
    expect(rows.every(row => row.champion && row.promotion)).toBe(true);
  });
});
