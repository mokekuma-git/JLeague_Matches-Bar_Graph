import { existsSync, readFileSync } from 'node:fs';
import yaml from 'js-yaml';
import { describe, expect, it } from 'vitest';
import { getCsvFilename } from '../config/season-map';
import { buildCompetitionGroups, resolveInitialSelection } from '../matches-orchestration';
import type { SeasonMap } from '../types/season';

const docs = new URL('../../../docs/', import.meta.url);
const seasonMap = yaml.load(readFileSync(new URL('yaml/season_map.yaml', docs), 'utf8')) as SeasonMap;
const groups = buildCompetitionGroups(seasonMap);
const competitions = groups.flatMap(group => group.competitions);
const findCompetition = (key: string) => competitions.find(competition => competition.key === key);
const resolve = (
  url: Parameters<typeof resolveInitialSelection>[1] = {},
  prefs: Parameters<typeof resolveInitialSelection>[2] = {},
) => resolveInitialSelection(groups, url, prefs);

describe('viewer selection', () => {
  it('uses valid URL, saved selection, and latest J1 in priority order', () => {
    const prefs = { competition: 'JYouthCup_2nd', season: '2025' };
    expect(resolve({ competition: 'WC_KO', season: '2026' }, prefs)).toMatchObject({
      competition: { key: 'WC' },
      edition: { key: '2026' },
      stage: { competition: 'WC_KO', season: '2026', viewType: 'bracket' },
    });
    expect(resolve({ competition: 'unknown' }, prefs)).toMatchObject({
      competition: { key: 'JYouthCup' },
      stage: { competition: 'JYouthCup_2nd', season: '2025', viewType: 'league' },
    });
    expect(resolve()).toMatchObject({ competition: { key: 'J1' }, edition: { key: '26-27' } });
    expect(resolveInitialSelection([], {}, {})).toBeUndefined();
  });

  it('resolves partial legacy URL selections within their source competition', () => {
    expect(resolve({ competition: 'JYouthCup_KO' }))
      .toMatchObject({ edition: { key: '2026' }, stage: { competition: 'JYouthCup_KO' } });
    expect(resolve({ competition: 'JYouthCup_KO' }, { competition: 'JYouthCup_1st', season: '2025' }))
      .toMatchObject({ edition: { key: '2025' }, stage: { competition: 'JYouthCup_KO' } });
    expect(resolve({ season: '2025' }, { competition: 'JYouthCup_KO', season: '2026' }))
      .toMatchObject({ edition: { key: '2025' }, stage: { competition: 'JYouthCup_KO' } });
    expect(resolve({ competition: 'WC_KO', season: '2022' })?.stage.season).toBe('2026');
    expect(resolve({ competition: 'typo', season: '2024' })?.stage.season).toBe('2024');
  });

  it('groups split competitions by the stages actually configured for each edition', () => {
    const stages = (key: string) => findCompetition(key)?.editions.map(edition =>
      [edition.key, edition.stages.map(stage => stage.competition)]);
    expect(stages('JYouthCup')).toEqual([
      ['26-27', ['JYouthCup_1st']],
      ['2026', ['JYouthCup_KO']],
      ['2025', ['JYouthCup_1st', 'JYouthCup_2nd', 'JYouthCup_KO']],
    ]);
    expect(stages('WC')).toEqual([
      ['2026', ['WC_GS', 'WC_KO', 'WC_AFC']],
      ['2022', ['WC_GS', 'WC_AFC']],
    ]);
    expect(stages('WE_Cup')?.[0]).toEqual(['26-27', ['WE_Cup']]);
    expect(findCompetition('Olympic')?.editions.map(edition => edition.label)).toEqual([
      'パリ2024', '東京2020（2021年開催）',
    ]);
  });

  it('reopens the right historical J1 stage and the regional stages of 2026', () => {
    expect(resolve({ competition: 'J1', season: '2015B' })).toMatchObject({
      edition: { key: '2015', stages: [{ key: 'A' }, { key: 'B' }] },
      stage: { key: 'B', season: '2015B' },
    });
    expect(resolve({ competition: 'J1', season: '2015' })?.stage.season).toBe('2015A');
    expect(resolve({ competition: 'J1', season: '1996' })?.stage.season).toBe('1996');
    expect(resolve({ competition: 'J1', season: '2026West' })).toMatchObject({
      edition: { key: '2026', stageLabel: 'label.region', stages: [{ key: 'East' }, { key: 'West' }] },
      stage: { season: '2026West' },
    });
    expect(resolve({ competition: 'J2', season: '2026WestB' })).toMatchObject({
      edition: {
        key: '2026',
        stageLabel: 'label.region',
        stages: [{ key: 'EastA' }, { key: 'EastB' }, { key: 'WestA' }, { key: 'WestB' }],
      },
      stage: { season: '2026WestB' },
    });
  });

  it('skips bracket entries without render metadata', () => {
    const catalog = buildCompetitionGroups({
      example: {
        competitions: {
          cup: {
            view_type: ['bracket'],
            seasons: { '2025': { bracket_round_start: '１回戦' }, '2026': {} },
          },
        },
      },
    });
    expect(catalog[0].competitions[0].editions.map(edition => edition.key)).toEqual(['2025']);
  });

  it('keeps all published legacy selections and never offers a stage without a CSV', () => {
    const visibleSelections = competitions.flatMap(competition =>
      competition.editions.flatMap(edition => edition.stages.map(stage => [stage.competition, stage.season])),
    );
    const publishedSelections = Object.values(seasonMap).flatMap(family =>
      Object.entries(family.competitions).flatMap(([competition, entry]) =>
        Object.keys(entry.seasons)
          .filter(season => existsSync(new URL(getCsvFilename(competition, season), docs)))
          .map(season => [competition, season]),
      ),
    );

    expect(visibleSelections.sort()).toEqual(publishedSelections.sort());
    for (const [competition, season] of visibleSelections) {
      expect(resolve({ competition, season })?.stage).toMatchObject({ competition, season });
    }
  });
});
