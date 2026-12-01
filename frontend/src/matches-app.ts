// Unified league / bracket viewer orchestrator.

import { loadSeasonMap } from './config/season-map';
import {
  BRACKET_NAMESPACED_IDS,
  initBracketView,
} from './bracket-view';
import {
  initLeagueView,
  LEAGUE_NAMESPACED_IDS,
} from './league-view';
import { clearPrefs, loadPrefs, savePrefs } from './storage/local-storage';
import type { SeasonMap } from './types/season';
import {
  createSharedDateState,
  normalizeTargetDate,
  readUrlParams,
  restoreLocaleAndApplyI18n,
  writeUrlParams,
} from './view-bootstrap';
import type { SharedDateState } from './view-bootstrap';
import { t } from './i18n';
import { buildCompetitionGroups, resolveInitialSelection, type ViewerSelection } from './matches-orchestration';

function setOptions(select: HTMLSelectElement, options: readonly { key: string; label: string }[]): void {
  select.replaceChildren(...options.map(({ key, label }) => new Option(label, key)));
}

/**
 * Persist the one piece of viewer state both views share. Scale and future
 * opacity are owned and saved by each view under its own key (#302).
 */
function persistSharedDateState(shared: SharedDateState): void {
  shared.targetDate = normalizeTargetDate(shared.targetDate);
  savePrefs({ targetDate: shared.targetDate ?? undefined });
}

async function main(): Promise<void> {
  const prefs = loadPrefs();
  const savedLocale = restoreLocaleAndApplyI18n(prefs.locale);
  const status = document.getElementById('league_status_msg');

  let seasonMap: SeasonMap;
  try {
    seasonMap = await loadSeasonMap();
  } catch (error) {
    if (status) status.textContent = t('status.seasonMapError');
    console.error('Failed to load season map:', error);
    return;
  }

  const viewRoot = document.getElementById('view_root');
  const competitionSelect = document.getElementById('competition_key') as HTMLSelectElement | null;
  const seasonSelect = document.getElementById('season_key') as HTMLSelectElement | null;
  const stageSelect = document.getElementById('stage_key') as HTMLSelectElement | null;
  const stageLabel = document.getElementById('stage_label');
  const stageLabelText = document.getElementById('stage_label_text');
  if (!viewRoot || !competitionSelect || !seasonSelect || !stageSelect || !stageLabel || !stageLabelText) {
    throw new Error('Unified viewer shell is incomplete');
  }

  const shared = createSharedDateState(prefs);
  if (prefs.targetDate && prefs.targetDate !== shared.targetDate) {
    savePrefs({ targetDate: shared.targetDate ?? undefined });
  }
  const context = {
    shared,
    onViewerChange: () => persistSharedDateState(shared),
  };
  const leagueView = initLeagueView(LEAGUE_NAMESPACED_IDS, context);
  const bracketView = initBracketView(BRACKET_NAMESPACED_IDS, context);
  const handles = { league: leagueView, bracket: bracketView };

  const groups = buildCompetitionGroups(seasonMap);
  const competitions = new Map(groups.flatMap(group =>
    group.competitions.map(competition => [competition.key, competition] as const)));
  for (const group of groups) {
    const options = group.competitions.map(({ key, label }) => new Option(label, key));
    if (groups.length === 1 || (options.length === 1 && options[0].text === group.label)) {
      competitionSelect.append(...options);
    } else {
      const optionGroup = document.createElement('optgroup');
      optionGroup.label = group.label;
      optionGroup.append(...options);
      competitionSelect.append(optionGroup);
    }
  }

  let active: ViewerSelection | undefined;
  const activate = (next: ViewerSelection): void => {
    const { competition, edition, stage } = next;
    if (active?.competition !== competition) {
      competitionSelect.value = competition.key;
      setOptions(seasonSelect, competition.editions);
    }
    if (active?.edition !== edition) {
      seasonSelect.value = edition.key;
      stageLabel.hidden = edition.stages.length < 2;
      stageLabelText.textContent = t(edition.stageLabel);
      setOptions(stageSelect, edition.stages);
    }
    stageSelect.value = stage.key;

    const previousView = active?.stage.viewType;
    if (previousView && previousView !== stage.viewType) {
      handles[previousView].deactivate();
    }
    viewRoot.dataset.active = stage.viewType;
    active = next;

    const selection = { competition: stage.competition, season: stage.season };
    writeUrlParams(selection.competition, selection.season);
    savePrefs(selection);
    handles[stage.viewType].activate(seasonMap, selection);
  };

  const initial = resolveInitialSelection(groups, readUrlParams(), prefs);
  if (!initial) {
    viewRoot.dataset.active = 'league';
    if (status) status.textContent = t('status.noDisplayableSeason');
    return;
  }

  competitionSelect.addEventListener('change', () => {
    const competition = competitions.get(competitionSelect.value);
    const edition = competition?.editions[0];
    if (competition && edition) activate({ competition, edition, stage: edition.stages[0] });
  });
  seasonSelect.addEventListener('change', () => {
    if (!active) return;
    const { competition, stage } = active;
    const edition = competition.editions.find(edition => edition.key === seasonSelect.value);
    if (!edition) return;
    const nextStage = edition.stages.find(candidate => candidate.key === stage.key) ?? edition.stages[0];
    activate({ competition, edition, stage: nextStage });
  });
  stageSelect.addEventListener('change', () => {
    if (!active) return;
    const stage = active.edition.stages.find(stage => stage.key === stageSelect.value);
    if (stage) activate({ ...active, stage });
  });

  const localeSelect = document.getElementById('locale_key') as HTMLSelectElement | null;
  if (localeSelect) {
    if (savedLocale) localeSelect.value = savedLocale;
    localeSelect.addEventListener('change', () => {
      savePrefs({ locale: localeSelect.value });
      location.reload();
    });
  }
  document.getElementById('reset_prefs')?.addEventListener('click', () => {
    clearPrefs();
    location.assign(location.pathname);
  });

  // Leave pending only after season_map and the initial view have been resolved.
  activate(initial);
}

main().catch(console.error);
