import { resolveCompetitionViewType } from './config/season-map';
import { t, type MessageKey } from './i18n';
import type { RawSeasonEntry, SeasonMap, ViewType } from './types/season';

export interface InitialSelectionSource {
  competition?: string;
  season?: string;
}

interface StageChoice {
  key: string;
  label: string;
  viewType: ViewType;
  competition: string;
  season: string;
}

interface EditionChoice {
  key: string;
  label: string;
  stageLabel: 'label.stage' | 'label.region';
  stages: StageChoice[];
}

interface CompetitionChoice {
  key: string;
  label: string;
  editions: EditionChoice[];
}

interface CompetitionGroup {
  label: string;
  competitions: CompetitionChoice[];
}

export interface ViewerSelection {
  competition: CompetitionChoice;
  edition: EditionChoice;
  stage: StageChoice;
}

// A stage's source key still identifies its existing season_map entry and CSV.
const groupedCompetitions: {
  key: string;
  label: MessageKey;
  stages: Readonly<Record<string, MessageKey>>;
}[] = [
  {
    key: 'WC',
    label: 'competition.worldCup',
    stages: { WC_GS: 'stage.group', WC_KO: 'stage.knockout', WC_AFC: 'stage.asianQualifiers' },
  },
  {
    key: 'Olympic',
    label: 'competition.olympics',
    stages: { Olympic_GS: 'stage.group' },
  },
  {
    key: 'U21',
    label: 'competition.u21League',
    stages: { U21_League: 'stage.league', U21_PO: 'stage.playoff' },
  },
  {
    key: 'JYouthCup',
    label: 'competition.youthCup',
    stages: {
      JYouthCup_1st: 'stage.firstRound',
      JYouthCup_2nd: 'stage.secondRound',
      JYouthCup_KO: 'stage.knockoutRound',
    },
  },
  {
    key: 'WE_Cup',
    label: 'competition.weCup',
    stages: { WE_Cup: 'stage.league', WE_Cup_KO: 'stage.knockout' },
  },
  {
    key: 'ACL_GS',
    label: 'competition.acl',
    stages: { ACL_GS: 'stage.group' },
  },
  {
    key: 'ACL_Elite',
    label: 'competition.aclElite',
    stages: { ACL_Elite: 'stage.league' },
  },
];

function seasonSortKey(key: string): string {
  return /^\d{2}-\d{2}$/.test(key) ? '20' + key : key;
}

function editionLabel(competition: string, key: string, regional: boolean): string {
  if (regional) return t('season.jLeagueSpecial2026');
  if (competition === 'Olympic' && key === '2021') return t('season.tokyo2020');
  if (competition === 'Olympic' && key === '2024') return t('season.paris2024');
  if (/^\d{2}-\d{2}$/.test(key)) return '20' + key.replace('-', '/');
  return key;
}

function describeStage(competition: string, season: string, entry: RawSeasonEntry, label?: MessageKey) {
  const regional = (competition === 'J1' || competition === 'J2')
    ? /^(2026)((?:East|West)[AB]?)$/.exec(season) : null;
  if (regional) {
    const [, year, region] = regional;
    return { edition: year, key: region, label: entry.group_display ?? region, regional: true };
  }
  const twoStage = competition === 'J1' ? /^(\d{4})([AB])$/.exec(season) : null;
  if (twoStage) {
    const [, year, stage] = twoStage;
    return { edition: year, key: stage, label: t(stage === 'A' ? 'stage.first' : 'stage.second'), regional: false };
  }
  return { edition: season, key: competition, label: t(label ?? 'stage.fullSeason'), regional: false };
}

export function buildCompetitionGroups(seasonMap: SeasonMap): CompetitionGroup[] {
  const groups: CompetitionGroup[] = [];
  for (const [familyKey, family] of Object.entries(seasonMap)) {
    const competitions = new Map<string, CompetitionChoice>();
    for (const [sourceKey, source] of Object.entries(family.competitions)) {
      let viewType: ViewType;
      try {
        viewType = resolveCompetitionViewType(family, source);
      } catch (error) {
        console.warn(`Skipping competition "${sourceKey}":`, error);
        continue;
      }

      const group = groupedCompetitions.find(group => Object.keys(group.stages).includes(sourceKey));
      const key = group?.key ?? sourceKey;
      const seasons = Object.keys(source.seasons).sort();
      for (const season of seasons) {
        const entry = source.seasons[season];
        if (source.viewer_hidden_seasons?.includes(season)) continue;
        if (viewType === 'bracket' && entry.bracket_blocks == null && entry.bracket_round_start == null) continue;

        let competition = competitions.get(key);
        if (!competition) {
          competition = { key, label: group ? t(group.label) : source.league_display ?? key, editions: [] };
          competitions.set(key, competition);
        }

        const stage = describeStage(sourceKey, season, entry, group?.stages[sourceKey]);
        let edition = competition.editions.find(edition => edition.key === stage.edition);
        if (!edition) {
          edition = {
            key: stage.edition,
            label: editionLabel(key, stage.edition, stage.regional),
            stageLabel: stage.regional ? 'label.region' : 'label.stage',
            stages: [],
          };
          competition.editions.push(edition);
        }
        edition.stages.push({ key: stage.key, label: stage.label, viewType, competition: sourceKey, season });
      }
    }
    if (competitions.size === 0) continue;
    const choices = [...competitions.values()];
    for (const choice of choices) {
      choice.editions.sort((a, b) => seasonSortKey(b.key).localeCompare(seasonSortKey(a.key)));
    }
    groups.push({ label: family.display_name ?? familyKey, competitions: choices });
  }
  return groups;
}

/** Project a URL or saved CSV selection onto the three controls. */
export function resolveInitialSelection(
  groups: readonly CompetitionGroup[],
  url: InitialSelectionSource,
  prefs: InitialSelectionSource,
): ViewerSelection | undefined {
  const competitions = groups.flatMap(group => group.competitions);
  for (const requested of [url.competition, prefs.competition, 'J1', competitions[0]?.key]) {
    if (!requested) continue;
    const matchesSource = (stage: StageChoice) => stage.competition === requested;
    const fromSource = competitions.find(choice => choice.editions.some(edition => edition.stages.some(matchesSource)));
    const competition = fromSource ?? competitions.find(choice => choice.key === requested);
    if (!competition) continue;

    for (const source of [url, prefs]) {
      if (!source.season) continue;
      for (const edition of competition.editions) {
        const stage = edition.stages.find(stage => (!fromSource || matchesSource(stage)) && stage.season === source.season);
        if (stage) return { competition, edition, stage };
      }
      // Accept an edition key even when the corresponding CSV uses a stage suffix.
      const edition = competition.editions.find(edition => edition.key === source.season);
      const stage = fromSource ? edition?.stages.find(matchesSource) : edition?.stages[0];
      if (edition && stage) return { competition, edition, stage };
    }

    for (const edition of competition.editions) {
      const stage = fromSource ? edition.stages.find(matchesSource) : edition.stages[0];
      if (stage) return { competition, edition, stage };
    }
  }
  return undefined;
}
