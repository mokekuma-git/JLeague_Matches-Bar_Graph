// Raw CSV row as returned by PapaParse.
// Field names match the CSV header columns in docs/csv/*.csv exactly.
export interface RawMatchRow {
  match_date: string;
  section_no: string;              // Positive = league/group stage, negative = KO depth (-1 final)
  match_index_in_section: string;  // 1-indexed round-local pairing/order number
  start_time: string;
  stadium: string;
  home_team: string;
  home_goal: string;
  away_goal: string;
  away_team: string;
  status: string;
  broadcast?: string;       // TV / streaming info (column may be absent)
  attendance?: string;      // Attendance count (column may be absent)
  group?: string;           // Home team's group; only in group-stage CSVs (column may be absent)
  away_group?: string;      // Away team's group in an interleague match (column may be absent)
  home_pk_score?: string;   // Only in matches with PK shootout (column may be absent)
  away_pk_score?: string;
  home_score_ex?: string;   // Extra-time score (column may be absent; Tier 4 preparation)
  away_score_ex?: string;
  round?: string;           // Tournament round name (column may be absent)
  match_number?: string;    // Tournament match number (column may be absent)
  leg?: string;             // H&A leg number: 1 or 2 (column may be absent)
  timezone?: string;        // Source IANA TZ of start_time (column may be absent)
  advantage_team?: string;  // League-rank priority on a completed KO draw (optional)
}

// Per-match data from a single team's perspective, produced by parse_csvresults.
export interface TeamMatch {
  is_home: boolean;
  opponent: string;
  goal_get: number | null;   // null = unplayed match
  goal_lose: number | null;
  // pk_get/pk_lose: always present after parsing; null means no PK shootout.
  // Using | null (not ?) because the property is always set, but may be null.
  pk_get: number | null;
  pk_lose: number | null;
  score_ex_get: number | null;
  score_ex_lose: number | null;
  has_result: boolean;
  point: number;
  match_date: string;
  section_no: number; // Same sign convention as RawMatchRow.section_no
  stadium: string;
  start_time: string;
  status: string;
  live: boolean;
  // Resolved source IANA TZ of start_time (row.timezone ?? season timezone).
  // undefined = display start_time/match_date as-is (no conversion).
  timezone?: string;
}

// Classification of a single match result.
// Ordered by descending points in the most common system.
// Used as both classifyResult() return type and TeamStats.resultCounts key.
export type MatchResult = 'win' | 'ex_win' | 'pk_win' | 'draw' | 'pk_loss' | 'ex_loss' | 'loss';

// Aggregated statistics for a single view (latest or display-time).
// Managed as two instances on TeamData: latestStats (full season) and displayStats (up to targetDate).
export class TeamStats {
  point = 0;
  avlbl_pt = 0;
  goal_diff = 0;
  goal_get = 0;
  all_game = 0;
  rest_games: Record<string, number> = {};
  avrg_pt = 0;

  /** Per-result-type match counts. Key = MatchResult literal. */
  readonly resultCounts: Record<MatchResult, number> = {
    win: 0, ex_win: 0, pk_win: 0, draw: 0, pk_loss: 0, ex_loss: 0, loss: 0,
  };

  /** Record a completed match. */
  recordMatch(result: MatchResult, goalGet: number, goalLose: number, matchPoint: number): void {
    this.point += matchPoint;
    this.avlbl_pt += matchPoint;
    this.all_game += 1;
    this.goal_diff += goalGet - goalLose;
    this.goal_get += goalGet;
    this.resultCounts[result] += 1;
  }

  /** Record an unplayed or beyond-cutoff match. */
  addUnplayedMatch(opponent: string, maxPt: number): void {
    this.avlbl_pt += maxPt;
    this.rest_games[opponent] = (this.rest_games[opponent] ?? 0) + 1;
  }

  /** Compute derived fields after all matches recorded. */
  finalize(): void {
    this.avrg_pt = this.all_game === 0 ? 0 : this.point / this.all_game;
  }
}

// Full team data: match list combined with aggregated stats.
export interface TeamData {
  df: TeamMatch[];
  latestStats: TeamStats;    // latest (full season)
  displayStats: TeamStats;   // display-time (up to targetDate)
}

// group name → team name → TeamData
// Example: { "matches": { "鹿島": TeamData, "柏": TeamData } }
// For group-stage competitions: { "DefaultGroup": { ... } }
export type TeamMap = Record<string, Record<string, TeamData>>;
