"""Shared utilities for match CSV processing across all competitions.

Provides CSV I/O, timestamp management, DataFrame comparison, date parsing,
season-map loading, and CLI argument parsing utilities.  Competition-specific
logic lives in dedicated scripts (e.g. read_jleague_matches.py,
read_jfamatch.py).

Usage::

    from match_utils import mu, get_season_from_date

    config = mu.init_config('config/jleague.yaml')
    mu.update_if_diff(match_df, csv_path)
"""
from datetime import date
from datetime import datetime
from datetime import tzinfo
import logging
from os import PathLike
from pathlib import Path
import re

import yaml
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from set_config import Config

logger = logging.getLogger(__name__)

_FW_DIGITS = str.maketrans('０１２３４５６７８９', '0123456789')
_GROUP_STAGE_ROUND_RE = re.compile(r'^第(\d+)節')


def _sort_match_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Sort match-like DataFrames using the best available stable key set."""
    sort_keys = [
        col for col in [
            'group', 'section_no', 'round', 'match_number',
            'match_date', 'home_team', 'away_team',
        ]
        if col in df.columns
    ]
    if not sort_keys:
        return df.reset_index(drop=True)
    return df.sort_values(sort_keys).reset_index(drop=True)


def _as_stored(df: pd.DataFrame) -> pd.DataFrame:
    """Reduce a match frame to the text the CSV would hold.

    Two frames holding the same matches never agree on their dtypes: one read
    back from a CSV carries pandas' string dtype, while one built from a fetch
    falls back to object as soon as it is concatenated with the empty frame a
    match-less page returns.  DataFrame.equals() compares dtypes as well as
    values, so it called every fetch a change and the writer ran every time.
    Comparing the stored text keeps the question on what reaches the file.

    Args:
        df (pd.DataFrame): Match DataFrame to reduce.

    Returns:
        pd.DataFrame: Sorted frame of strings, without 'match_index_in_section'.
    """
    stored = df.drop(columns=['match_index_in_section'], errors='ignore').fillna('')
    stored = _normalize_df_for_csv(stored)
    stored = stored.reindex(sorted(stored.columns), axis=1).astype(str)
    return _sort_match_rows(stored)


def _ensure_tzinfo(tz: str | tzinfo) -> tzinfo:
    """Convert a timezone string to a tzinfo object if needed."""
    if isinstance(tz, str):
        return ZoneInfo(tz)
    return tz


# ---------------------------------------------------------------------------
# CSV column schema (module-level constant)
# ---------------------------------------------------------------------------
# Schema for CSV output columns: column_name -> type string.
#   'int'          : always an integer (section_no, match_index_in_section, etc.)
#   'nullable_int' : integer when the match has been played, empty string otherwise
#                    (home_goal, away_goal, etc.)
#   'str'          : plain string
# section_no semantics:
#   positive = league/group-stage matchday number
#   negative = tournament bracket depth (-1 final, -2 semifinal, ...)
# Extend this dict whenever a new column is added to the CSV.
CSV_COLUMN_SCHEMA: dict[str, str] = {
    'match_date': 'str',
    'section_no': 'int',
    'match_index_in_section': 'int',
    'start_time': 'str',
    'stadium': 'str',
    'home_team': 'str',
    'home_goal': 'nullable_int',
    'away_goal': 'nullable_int',
    'away_team': 'str',
    'status': 'str',
    'broadcast': 'str',               # TV / streaming info (column may be absent)
    'attendance': 'nullable_int',     # Attendance count (column may be absent)
    'group': 'str',                   # Home team's group (column may be absent)
    'away_group': 'str',              # Away team's group if another one (column may be absent)
    'home_pk_score': 'nullable_int',  # PK shootout (column may be absent)
    'away_pk_score': 'nullable_int',  # PK shootout (column may be absent)
    'home_score_ex': 'nullable_int',  # Extra-time score (column may be absent)
    'away_score_ex': 'nullable_int',  # Extra-time score (column may be absent)
    'round': 'str',                   # Tournament round name (column may be absent)
    'match_number': 'nullable_int',   # Tournament match number (column may be absent)
    'leg': 'nullable_int',             # H&A leg number: 1 or 2 (column may be absent)
    'timezone': 'str',                # Source IANA TZ of start_time (column may be absent)
    'advantage_team': 'str',          # Explicit league-rank priority on a completed KO draw
}


# Valid point_system values.  Must match PointSystem type / POINT_MAPS keys
# on the TypeScript side (frontend/src/types/config.ts).
# Verified by scripts/check_type_sync.py in CI.
POINT_SYSTEM_VALUES: set[str] = {
    'standard', 'victory-count',
    'win3all-pkloss1', 'graduated-win', 'ex-win-2', 'pk-win2-loss1',
}


# ---------------------------------------------------------------------------
# SeasonEntry: typed representation of a season_map.yaml entry
# ---------------------------------------------------------------------------
class SeasonEntry:
    """Parsed season entry from season_map.yaml.

    Corresponds to the raw YAML object::

        {
            "team_count": 10, "promotion_count": 1, "relegation_count": 0,
            "teams": [...], "point_system": "pk-win2-loss1", ...
        }
    """

    REQUIRED_KEYS: set[str] = set()

    COMPETITION_DEFAULTABLE_KEYS: set[str] = {
        'team_count', 'promotion_count', 'relegation_count',
    }

    OPTIONAL_KEYS: set[str] = {
        'teams',
        'rank_properties', 'group_display', 'url_category',
        'league_display', 'point_system', 'css_files',
        'team_rename_map', 'tiebreak_order', 'tiebreak_team_order', 'season_start_month',
        'shown_groups', 'cross_group_standing', 'interior_point_columns',
        'group_team_count', 'group_promotion_count', 'max_row_teams',
        'note', 'data_source', 'promotion_label',
        'aggregate_tiebreak_order',
        'bracket_round_start', 'round_start_options',
        'default_round_filter', 'bracket_blocks',
        'bracket_pairing_orders',
        'view_type',
        'timezone',
    }

    # Keys allowed inside a bracket_blocks item. The block-level bracket_order
    # is the single source of tournament structure (entry-level bracket_order
    # and teams are not used for tournaments).
    BRACKET_BLOCK_KEYS: set[str] = {
        'label', 'bracket_order', 'round_filter', 'bracket_round_start',
        'matchup_pairs', 'bracket_pairing_orders', 'inclusive_tree',
        'bracket_topology', 'topology_source',
    }

    # How a block's topology may be derived when bracket_topology is absent.
    # 'feeder_reference' = the CSV encodes it as "No.Xの勝者" slot text.
    # 'match_index' = section_no and match_index_in_section are the bracket position.
    TOPOLOGY_SOURCES: set[str] = {'feeder_reference', 'match_index'}

    KNOWN_KEYS: set[str] = REQUIRED_KEYS | COMPETITION_DEFAULTABLE_KEYS | OPTIONAL_KEYS

    def __init__(
            self,
            season_key: str,
            raw: dict,
            competition_defaults: dict[str, Any] | None = None,
            competition_view_types: list[str] | None = None):
        """Parse and validate a raw season entry object.

        Args:
            season_key: Season name (for error messages, e.g. '2026East').
            raw: Raw object from season_map.yaml.
            competition_defaults:
                Optional competition-level fallback values for required counts.

        Raises:
            ValueError: If required keys are missing.
            TypeError: If value types are wrong.
        """
        if not isinstance(raw, dict):
            raise TypeError(
                f"Season '{season_key}': expected dict, got {type(raw).__name__}")

        competition_defaults = competition_defaults or {}
        competition_view_types = competition_view_types or []

        missing = self.REQUIRED_KEYS - set(raw.keys())
        if missing:
            raise ValueError(
                f"Season '{season_key}': missing required keys: {missing}")

        teams = raw.get('teams', [])
        if teams is not None and not isinstance(teams, list):
            raise TypeError(
                f"Season '{season_key}': teams must be list, "
                f"got {type(teams).__name__}")

        raw_view_types = raw.get('view_type')
        if raw_view_types is None:
            view_types = competition_view_types
        elif isinstance(raw_view_types, list):
            view_types = raw_view_types
        else:
            view_types = [raw_view_types]
        bracket_default_count = 0 if 'bracket' in view_types else None

        inferred_team_count = len(teams) if teams else None
        missing_counts = {
            key for key in self.COMPETITION_DEFAULTABLE_KEYS
            if key not in raw
            and key not in competition_defaults
            and not (
                key in {'team_count', 'promotion_count', 'relegation_count'}
                and bracket_default_count is not None
            )
            and not (key == 'team_count' and inferred_team_count is not None)
        }
        if missing_counts:
            raise ValueError(
                f"Season '{season_key}': missing required keys after competition fallback: "
                f"{missing_counts}")

        resolved_counts = {}
        for key in self.COMPETITION_DEFAULTABLE_KEYS:
            value = raw.get(key, competition_defaults.get(key))
            if key == 'team_count' and value is None:
                value = inferred_team_count if inferred_team_count is not None else bracket_default_count
            if key in {'promotion_count', 'relegation_count'} and value is None:
                value = bracket_default_count
            if not isinstance(value, int):
                raise TypeError(
                    f"Season '{season_key}': {key} must be int, "
                    f"got {type(value).__name__}")
            resolved_counts[key] = value

        group_team_count = raw.get('group_team_count')
        if group_team_count is not None:
            if isinstance(group_team_count, int):
                pass
            elif isinstance(group_team_count, dict):
                invalid = [
                    key for key, value in group_team_count.items()
                    if not isinstance(key, str) or not isinstance(value, int)
                ]
                if invalid:
                    raise TypeError(
                        f"Season '{season_key}': group_team_count dict must be str -> int")
            else:
                raise TypeError(
                    f"Season '{season_key}': group_team_count must be int or dict, "
                    f"got {type(group_team_count).__name__}")

        group_promotion_count = raw.get('group_promotion_count')
        if group_promotion_count is not None and (
                not isinstance(group_promotion_count, dict)
                or any(not isinstance(key, str) or type(value) is not int or value < 0
                       for key, value in group_promotion_count.items())):
            raise TypeError(
                f"Season '{season_key}': group_promotion_count must be str -> nonnegative int")

        tiebreak_team_order = raw.get('tiebreak_team_order')
        if tiebreak_team_order is not None:
            if (not isinstance(tiebreak_team_order, list)
                    or any(not isinstance(name, str) for name in tiebreak_team_order)):
                raise TypeError(
                    f"Season '{season_key}': tiebreak_team_order must be list[str]")
            if len(tiebreak_team_order) != len(set(tiebreak_team_order)):
                raise ValueError(
                    f"Season '{season_key}': tiebreak_team_order must contain unique names")

        self.team_count: int = resolved_counts['team_count']
        self.promotion_count: int = resolved_counts['promotion_count']
        self.relegation_count: int = resolved_counts['relegation_count']
        self.teams: list[str] = teams or []
        self.options: dict[str, Any] = {
            k: v for k, v in raw.items()
            if k not in self.REQUIRED_KEYS | self.COMPETITION_DEFAULTABLE_KEYS
        }

        unknown = set(self.options.keys()) - self.OPTIONAL_KEYS
        if unknown:
            logger.warning("Season '%s': unknown option keys: %s", season_key, unknown)
        ps = self.options.get('point_system')
        if ps is not None and ps not in POINT_SYSTEM_VALUES:
            logger.warning("Season '%s': unknown point_system: '%s'", season_key, ps)

        if teams and view_types == ['bracket']:
            logger.warning(
                "Season '%s': teams is derived for tournament seasons; "
                "write the order into bracket_blocks instead", season_key)
        self._validate_bracket_blocks(season_key, self.options.get('bracket_blocks'))

    def _validate_bracket_blocks(self, season_key: str, blocks: Any) -> None:
        """Validate bracket_blocks structure and inclusive_tree consistency.

        Raises:
            TypeError: If blocks is not a list of dicts with a str label.
        """
        if blocks is None:
            return
        if not isinstance(blocks, list):
            raise TypeError(
                f"Season '{season_key}': bracket_blocks must be list, "
                f"got {type(blocks).__name__}")
        marked = 0
        for i, block in enumerate(blocks):
            if not isinstance(block, dict) or not isinstance(block.get('label'), str):
                raise TypeError(
                    f"Season '{season_key}': bracket_blocks[{i}] must be "
                    f"a dict with a str 'label'")
            unknown = set(block.keys()) - self.BRACKET_BLOCK_KEYS
            if unknown:
                logger.warning(
                    "Season '%s': bracket_blocks[%d] (%s): unknown keys: %s",
                    season_key, i, block['label'], unknown)
            self._validate_bracket_topology(season_key, i, block)
            if block.get('inclusive_tree'):
                if block.get('matchup_pairs'):
                    logger.warning(
                        "Season '%s': bracket_blocks[%d] (%s): inclusive_tree "
                        "on a matchup_pairs block has no effect",
                        season_key, i, block['label'])
                else:
                    marked += 1
        if marked > 1:
            logger.warning(
                "Season '%s': multiple bracket_blocks marked inclusive_tree; "
                "only one main tree block is allowed", season_key)

    def _validate_bracket_topology(self, season_key: str, index: int, block: dict) -> None:
        """Validate a block's bracket_topology shape.

        bracket_topology lists match_number per round, from the entry round up to
        the final, each round in bracket position order. The bracket is a binary
        tree, so each round must be half the length of the one below it, and the
        entry round must have one match per bracket_order pair.
        """
        where = f"Season '{season_key}': bracket_blocks[{index}] ({block['label']})"
        source = block.get('topology_source')
        if source is not None and source not in self.TOPOLOGY_SOURCES:
            raise ValueError(
                f"{where}: unknown topology_source {source!r}; "
                f"expected one of {sorted(self.TOPOLOGY_SOURCES)}")
        topology = block.get('bracket_topology')
        if topology is None:
            return
        if not isinstance(topology, list) or not topology:
            raise TypeError(f"{where}: bracket_topology must be a non-empty list")
        for level, numbers in enumerate(topology):
            if not isinstance(numbers, list) or not numbers:
                raise TypeError(
                    f"{where}: bracket_topology[{level}] must be a non-empty list")
            if not all(isinstance(n, int) and not isinstance(n, bool) for n in numbers):
                raise TypeError(
                    f"{where}: bracket_topology[{level}] must contain only int match numbers")
            if level and len(topology[level - 1]) != len(numbers) * 2:
                raise ValueError(
                    f"{where}: bracket_topology[{level}] has {len(numbers)} matches; "
                    f"expected {len(topology[level - 1]) // 2} "
                    f"(half of round {level - 1})")
        if len(topology[-1]) != 1:
            raise ValueError(
                f"{where}: bracket_topology must end with a single match, "
                f"got {len(topology[-1])}")
        duplicates = self._duplicated_match_numbers(topology)
        if duplicates:
            raise ValueError(
                f"{where}: bracket_topology repeats match numbers: {sorted(duplicates)}")
        order = block.get('bracket_order')
        if isinstance(order, list) and len(topology[0]) != len(order) // 2:
            raise ValueError(
                f"{where}: bracket_topology entry round has {len(topology[0])} matches "
                f"but bracket_order has {len(order)} slots "
                f"({len(order) // 2} expected)")

    @staticmethod
    def _duplicated_match_numbers(topology: list[list[int]]) -> set[int]:
        """Return match numbers appearing more than once across all rounds."""
        seen: set[int] = set()
        repeated: set[int] = set()
        for numbers in topology:
            for number in numbers:
                if number in seen:
                    repeated.add(number)
                seen.add(number)
        return repeated


class MatchUtils:
    """Stateful utilities for match CSV processing.

    Holds a loaded Config instance and provides methods that depend on it.
    Use the module-level singleton ``mu`` and call ``mu.init_config(path)``
    before using any other methods.
    """

    def __init__(self):
        self.config: Config | None = None

    def init_config(self, config_path: str | PathLike) -> Config:
        """Load a YAML config file and set it as the config.

        Args:
            config_path: Path to the YAML config file.

        Returns:
            Config: The loaded config object (also stored as self.config).
        """
        self.config = Config(config_path)
        return self.config

    # -------------------------------------------------------------------
    # Season-map loading
    # -------------------------------------------------------------------
    def load_season_map_raw(self) -> dict:
        """Load season_map.yaml and return the parsed dict.

        Returns:
            dict: The entire season_map.yaml content.
        """
        season_map_path = self.config.get_path('paths.season_map_file')
        with open(season_map_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)

    def load_season_map(self, family_key: str = None) -> dict[str, dict[str, SeasonEntry]]:
        """Load season_map.yaml and extract competitions for the given family.

        The 4-tier YAML has the structure:
            { family_key: { "competitions": { "J1": { "seasons": {...} }, ... } } }

        This function flattens and parses it to:
            { "J1": { "2026East": SeasonEntry(...), ... }, "J2": {...}, ... }

        Args:
            family_key: Top-level family key in season_map.yaml.
                        Defaults to the first family in the YAML.

        Returns:
            dict: Competition key -> {season_name: SeasonEntry}
        """
        raw = self.load_season_map_raw()
        if family_key is None:
            family_key = next(iter(raw))
        family = raw.get(family_key, {}).get('competitions', {})
        return {
            comp_key: {
                sk: SeasonEntry(
                    sk,
                    entry,
                    self._get_competition_count_defaults(comp),
                    self._get_competition_view_types(comp),
                )
                for sk, entry in comp.get('seasons', {}).items()
            }
            for comp_key, comp in family.items()
        }

    @staticmethod
    def _get_competition_count_defaults(comp: dict[str, Any]) -> dict[str, Any]:
        """Extract count defaults that may cascade from competition to season."""
        return {
            key: comp.get(key)
            for key in SeasonEntry.COMPETITION_DEFAULTABLE_KEYS
            if key in comp
        }

    @staticmethod
    def _get_competition_view_types(comp: dict[str, Any]) -> list[str]:
        """Extract competition-level view types as a normalized list."""
        view_types = comp.get('view_type')
        if view_types is None:
            return []
        if isinstance(view_types, list):
            return view_types
        return [view_types]

    def get_sub_seasons(self, competition: str, family_key: str = None) -> list[dict] | None:
        """Get sub-seasons for the given competition from season_map.yaml.

        For years with multiple sub-seasons (e.g. 2026East/2026West),
        returns a list of sub-season info dicts. For single-season years,
        returns an empty list. If no season entry exists for this competition,
        returns None (caller should skip this competition entirely).

        Args:
            competition: Competition key (e.g. 'J1', 'J2', 'J3')
            family_key: Top-level family key in season_map.yaml.
                        Defaults to the first family in the YAML.

        Returns:
            list[dict] | None:
                None       -- no season entry for config.season -> skip
                []         -- single season -> use standard update
                [dict,...] -- multi-group season -> use sub-season update
        """
        cfg = self.config
        season_map = self.load_season_map(family_key)
        if competition not in season_map:
            return None

        comp_seasons = season_map[competition]
        if hasattr(cfg, 'season'):
            season_str = str(cfg.season)
        else:
            prefix_counts: dict[str, int] = {}
            for key in comp_seasons:
                if len(key) < 4 or not key[:4].isdigit():
                    continue
                prefix = key[:4]
                if key != prefix:
                    prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
            season_prefixes = sorted(prefix for prefix, count in prefix_counts.items() if count >= 2)
            if not season_prefixes:
                return None
            season_str = season_prefixes[-1]
        sub_keys = sorted(k for k in comp_seasons if k.startswith(season_str) and k != season_str)

        # No entry at all for this season (neither bare key nor sub-keys)
        if not sub_keys and season_str not in comp_seasons:
            return None

        if len(sub_keys) <= 1:
            return []

        result = []
        for k in sub_keys:
            entry = comp_seasons[k]
            info = {
                'name': k,
                'teams': entry.teams,
                'team_count': entry.team_count,
                'group': k[len(season_str):],
            }
            opts = entry.options
            if 'group_display' in opts:
                info['group_display'] = opts['group_display']
            if 'url_category' in opts:
                info['url_category'] = opts['url_category']
            result.append(info)
        return result

    def get_csv_path(self, competition: str, season: str = None) -> str:
        """Get the path of CSV file from config file.

        Args:
            competition: Competition key (e.g. 'J1', 'J2', 'J3')
            season: Season name (e.g. '2026East'). Defaults to config.season.

        Returns:
            str: Path of CSV file

        Raises:
            KeyError: If the key 'paths.csv_format' is not found in the config file
        """
        cfg = self.config
        if season is None:
            season = cfg.season
        # CSV file path is also the key of Timestamp file, so handle it as a string
        return cfg.get_format_str('paths.csv_format', season=season, competition=competition)

    def resolve_season_start_month(self, family_key: str = None) -> int:
        """Resolve season_start_month for config.season via cascade.

        Looks up the matching season entry in season_map.yaml and resolves
        the season_start_month by cascading Family -> Competition -> SeasonEntry.
        Code default is 7 (autumn-spring, world standard).

        Args:
            family_key: Top-level family key in season_map.yaml.
                        Defaults to the first family in the YAML.

        Returns:
            int: The effective season_start_month for the current config.season.
        """
        raw = self.load_season_map_raw()
        if family_key is None:
            family_key = next(iter(raw))
        family = raw.get(family_key, {})
        family_val = family.get('season_start_month', 7)  # code default

        season_str = str(self.config.season)
        for comp in family.get('competitions', {}).values():
            comp_val = comp.get('season_start_month', family_val)
            comp_defaults = self._get_competition_count_defaults(comp)
            comp_view_types = self._get_competition_view_types(comp)
            for sk, raw_entry in comp.get('seasons', {}).items():
                if sk.startswith(season_str):
                    entry = SeasonEntry(sk, raw_entry, comp_defaults, comp_view_types)
                    return entry.options.get('season_start_month', comp_val)
        return family_val

    # -------------------------------------------------------------------
    # Date utilities
    # -------------------------------------------------------------------
    def to_datetime_aspossible(self, val: str) -> str:
        """Convert to Timestamp format as much as possible and output in config.standard_date_format.

        Return the original string if conversion is not possible.

        Args:
            val (str): Date string to be converted

        Returns:
            str: Converted date string in standard format or original string if conversion fails
        """
        cfg = self.config
        try:
            return pd.to_datetime(val).date().strftime(cfg.standard_date_format)
        except (ValueError, TypeError):
            return val

    # -------------------------------------------------------------------
    # CSV I/O
    # -------------------------------------------------------------------
    def read_allmatches_csv(self, matches_file: str) -> pd.DataFrame:
        """Reconstruct the DataFrame structure by reading a match CSV file.

        Args:
            matches_file: The name of the file to read

        Returns:
            pd.DataFrame: DataFrame containing match data

        Raises:
            FileNotFoundError: If the specified file does not exist
            ValueError: If the date format is not recognized
            TypeError: If the date format is not recognized
            KeyError: If the DataFrame does not contain 'match_date' column
        """
        logger.info("Reading match file %s", matches_file)
        all_matches = pd.read_csv(matches_file, index_col=0, dtype=str, na_values='')
        if 'index' in all_matches.columns:
            all_matches = all_matches.drop(columns=['index'])
        all_matches['match_date'] = all_matches['match_date'].map(self.to_datetime_aspossible)
        all_matches['home_goal'] = all_matches['home_goal'].fillna('')
        all_matches['away_goal'] = all_matches['away_goal'].fillna('')
        if 'section_no' in all_matches.columns:
            all_matches['section_no'] = all_matches['section_no'].astype('int')
        if 'match_index_in_section' in all_matches.columns:
            all_matches['match_index_in_section'] = all_matches['match_index_in_section'].astype('int')
        # Convert NaN to output as null in JSON
        all_matches = all_matches.where(pd.notnull(all_matches), None)
        return all_matches

    def update_csv(self, match_df: pd.DataFrame, filename: str) -> None:
        """Receive a match DataFrame and filename, and create or update the CSV file.

        Args:
            match_df (pd.DataFrame): DataFrame containing match data
            filename (str): Name of the file to be updated

        Raises:
            ValueError: If no filename is provided
            TypeError: If the timestamp already has a timezone
        """
        logger.info("Update %s", filename)
        # Normalize column types (e.g. convert float-format goal strings to int strings).
        match_df = _normalize_df_for_csv(match_df)
        # When the match_date contains only date, it is converted and keeps the original format
        # (date only), but when a string is also included, it seems to output both date and time,
        # so convert the content of match_date to a string before outputting.
        match_df['match_date'] = match_df['match_date'].map(lambda x: str(x) if isinstance(x, date) else x)
        match_df.to_csv(filename, lineterminator='\n')
        self.update_timestamp(filename)

    # -------------------------------------------------------------------
    # DataFrame comparison
    # -------------------------------------------------------------------
    def matches_differ(self, foo_df: pd.DataFrame, bar_df: pd.DataFrame) -> bool:
        """Return True if two match DataFrames differ (ignoring 'match_index_in_section' and NaNs)."""
        _foo = _as_stored(foo_df)
        _bar = _as_stored(bar_df)

        if not _foo.equals(_bar):
            if logger.isEnabledFor(logging.DEBUG):
                df_comp = _foo.compare(_bar)
                for col_name in df_comp.columns.droplevel(1).unique():
                    logger.debug("%s\n%s", col_name, df_comp[col_name].dropna())
            return True
        return False

    def update_if_diff(self, match_df: pd.DataFrame, filename: str) -> bool:
        """Receive a match DataFrame and filename; overwrite the file if contents differ.

        Args:
            match_df (pd.DataFrame): DataFrame containing match data
            filename (str): Name of the file to be updated

        Returns:
            bool: True if the file was created or updated, False if no changes were found.

        Raises:
            ValueError: If no filename is provided.
        """
        # Raise error if filename is missing
        if not filename:
            raise ValueError("Filename is mandatory")

        # If the old file doesn't exist, write new CSV and exit
        if not Path(filename).exists():
            self.update_csv(match_df, filename)
            return True

        old_df = self.read_allmatches_csv(filename)
        # Overwrite if there are differences
        if self.matches_differ(match_df, old_df):
            self.update_csv(match_df, filename)
            return True

        # No changes found; do nothing
        logger.info("No changes found in %s", filename)
        return False

    # -------------------------------------------------------------------
    # Timestamp management
    # -------------------------------------------------------------------
    def update_timestamp(self, filename: str) -> None:
        """Read the timestamp record file and update the timestamp of the given filename to the current time.

        Args:
            filename (str): Name of the file to update the timestamp for

        Raises:
            ValueError:
            TypeError:
        """
        cfg = self.config
        timestamp_file = cfg.get_path('paths.timestamp_file')
        if timestamp_file.exists():
            timestamp = pd.read_csv(timestamp_file, index_col=0, parse_dates=[1])
            timestamp['date'] = timestamp['date'].apply(
                lambda x: x.tz_localize(cfg.timezone) if x.tz is None else x.tz_convert(cfg.timezone))
        else:
            timestamp = pd.DataFrame(columns=['date'])
            timestamp.index.name = 'file'
        timestamp.loc[filename] = datetime.now().astimezone(_ensure_tzinfo(cfg.timezone))
        if timestamp.index.duplicated().any():
            logger.warning("Duplicates in timestamp file were consolidated (keeping most recent values)")
            timestamp = drop_duplicated_indexes(timestamp)
        timestamp.to_csv(timestamp_file, lineterminator='\n')

    def get_timestamp_from_csv(self, filename: str) -> datetime:
        """Read the acquisition time from the match data update timestamp CSV.

        If the file does not exist, return the last modified time of the file.
        If the timestamp is not found, return the last modified time of the file.

        Args:
            filename (str): Name of the file to read the timestamp from

        Returns:
            datetime: Timestamp of the file in local time

        Raises:
            ValueError: If the filename is not found in the timestamp file
            TypeError: If the timestamp already has a timezone
        """
        cfg = self.config
        timestamp_file = cfg.get_path('paths.timestamp_file')
        if timestamp_file.exists():
            timestamp = pd.read_csv(timestamp_file, index_col=0, parse_dates=[1])
            timestamp = timestamp[~timestamp.index.duplicated(keep="first")]
            if filename in timestamp.index:
                return timestamp.loc[filename]['date']
        logger.info("Timestamp fallback to file mtime for %s", filename)
        return datetime.fromtimestamp(Path(filename).stat().st_mtime).astimezone(_ensure_tzinfo(cfg.timezone))


# Singleton instance
mu = MatchUtils()


# ---------------------------------------------------------------------------
# Standalone functions (no config dependency)
# ---------------------------------------------------------------------------
def normalize_round_label(round_text: str) -> str:
    """Return a canonical round label without leg suffix noise."""
    if round_text is None:
        return ''
    normalized = str(round_text).translate(_FW_DIGITS).strip()
    normalized = re.sub(r'[ 　]*第[12]戦$', '', normalized)
    normalized = re.sub(r'[ ]+(?:1st|2nd) Leg$', '', normalized, flags=re.IGNORECASE)
    return normalized.strip()


def _recalculate_match_index_in_section(df: pd.DataFrame) -> pd.DataFrame:
    """Recalculate match_index_in_section using section-aware ordering."""
    if 'section_no' not in df.columns:
        raise KeyError("section_no column is required")

    result = df.copy()
    result['_orig_order'] = range(len(result))
    result['_match_date_sort'] = pd.to_datetime(result.get('match_date', ''), errors='coerce')
    result['_existing_index_sort'] = pd.to_numeric(
        result.get('match_index_in_section', pd.Series(index=result.index)),
        errors='coerce',
    ).fillna(0)
    if 'leg' in result.columns:
        result['_leg_sort'] = pd.to_numeric(result['leg'], errors='coerce').fillna(0)
    else:
        result['_leg_sort'] = 0

    result = result.sort_values([
        'section_no', '_match_date_sort', '_leg_sort',
        '_existing_index_sort', 'home_team', 'away_team', '_orig_order',
    ]).copy()

    new_indexes: dict[int, int] = {}
    for _, group in result.groupby('section_no', sort=False):
        has_leg = (
            'leg' in group.columns
            and group['leg'].fillna('').astype(str).str.strip().ne('').any()
        )
        pair_to_index: dict[tuple[str, str], int] = {}
        next_index = 1
        for row_index, row in group.iterrows():
            order_key = int(row['_orig_order'])
            if has_leg:
                pair_key = tuple(sorted((str(row['home_team']), str(row['away_team']))))
                match_index = pair_to_index.setdefault(pair_key, len(pair_to_index) + 1)
            else:
                match_index = next_index
                next_index += 1
            new_indexes[order_key] = match_index

    result['match_index_in_section'] = result['_orig_order'].map(new_indexes)
    result = result.sort_values('_orig_order').drop(columns=[
        '_orig_order', '_match_date_sort', '_existing_index_sort', '_leg_sort',
    ])
    return result


def assign_bracket_section_no(df: pd.DataFrame) -> pd.DataFrame:
    """Assign section_no from round labels and recalculate round-local indexes."""
    if 'round' not in df.columns:
        raise KeyError("round column is required")

    result = df.copy()
    canonical_round = result['round'].fillna('').map(normalize_round_label)
    ko_round_info: dict[str, tuple[pd.Timestamp, int]] = {}
    section_numbers: list[int] = []

    for idx, (round_label, match_date) in enumerate(zip(canonical_round, result['match_date'].fillna(''))):
        gs_match = _GROUP_STAGE_ROUND_RE.match(round_label)
        if gs_match:
            section_numbers.append(int(gs_match.group(1)))
            continue

        parsed_date = pd.to_datetime(match_date, errors='coerce')
        previous = ko_round_info.get(round_label)
        round_info = (parsed_date, idx)
        if previous is None or (
            (pd.isna(previous[0]) and not pd.isna(parsed_date))
            or (not pd.isna(parsed_date) and (parsed_date, idx) < previous)
        ):
            ko_round_info[round_label] = round_info
        section_numbers.append(0)

    sorted_ko_rounds = sorted(
        ko_round_info.items(),
        key=lambda item: (pd.isna(item[1][0]), item[1][0], item[1][1]),
    )
    ko_section_map = {
        round_label: index - len(sorted_ko_rounds)
        for index, (round_label, _) in enumerate(sorted_ko_rounds)
    }

    result['section_no'] = [
        section if section != 0 else ko_section_map[round_label]
        for section, round_label in zip(section_numbers, canonical_round)
    ]
    return _recalculate_match_index_in_section(result)


def get_season_from_date(reference_date: date = None, season_start_month: int = 7) -> str:
    """Return the season string for the given date.

    Season naming rules:
    - season_start_month == 1 (calendar-year): "YYYY" (e.g. "2025", "2026")
    - season_start_month != 1 (cross-year): "YY-YY" (e.g. "26-27", "27-28")
      Months before start_month belong to the previous season.

    Args:
        reference_date: Date to use as reference. Defaults to today.
        season_start_month: Month when the season starts (1-12). Default 7.

    Returns:
        str: Season string (e.g. "2025", "2026", "26-27", "27-28")
    """
    if reference_date is None:
        reference_date = date.today()
    year = reference_date.year
    month = reference_date.month

    if season_start_month == 1:
        return str(year)

    start_year = year if month >= season_start_month else year - 1
    return f"{start_year % 100:02d}-{(start_year + 1) % 100:02d}"


def _normalize_df_for_csv(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize DataFrame columns to their declared types before CSV output.

    Converts 'nullable_int' columns from float-format strings (e.g. '2.0')
    to plain integer strings ('2'), leaving empty strings unchanged.
    Only columns present in the DataFrame and listed in CSV_COLUMN_SCHEMA
    are processed.

    Args:
        df (pd.DataFrame): Match DataFrame to normalize.

    Returns:
        pd.DataFrame: Normalized copy of the DataFrame.
    """
    df = df.copy()
    for col, dtype in CSV_COLUMN_SCHEMA.items():
        if col not in df.columns:
            continue
        if dtype == 'nullable_int':
            df[col] = df[col].fillna('').apply(
                lambda x: str(int(float(x))) if x != '' else x
            )
    return df


def drop_duplicated_indexes(df: pd.DataFrame) -> pd.DataFrame:
    """For rows in the DataFrame with duplicate 'file' indexes, keep only the latest one based on 'date'.

    Args:
        df (pd.DataFrame): DataFrame with duplicate indexes

    Returns:
        pd.DataFrame: DataFrame with duplicate indexes removed, keeping only the latest one
    """
    if df.index.name != 'file':
        raise ValueError("DataFrame index must be named 'file'")
    df = df.reset_index()
    df = df.sort_values(['file', 'date'], ascending=[True, False])
    df = df.drop_duplicates(subset=['file'], keep='first')
    df = df.set_index('file')
    return df


def parse_range_args(args: str) -> set[int]:
    """Parse a comma-separated list of numeric arguments.

    Accepts a list of numbers and ranges in the format "number-number" and creates a union of all elements.
    '1-3,5,7-10' -> [1, 2, 3, 5, 7, 8, 9, 10]

    Args:
        args (str): Comma-separated list of arguments

    Returns:
        set[int]: Set of integers representing the parsed arguments

    Raises:
        ValueError: If the argument is not a valid integer or range
        TypeError: If the argument is not a valid integer or range
    """
    return parse_range_list(args.split(','))


def parse_range_list(args: str) -> set[int]:
    """Parse a list of arguments.

    Accepts a list of numbers and ranges in the format "number-number" and creates a union of all elements.
    ['1-3', '5', '7-10'] -> [1, 2, 3, 5, 7, 8, 9, 10]

    Args:
        args (str): List of arguments to be parsed

    Returns:
        set[int]: Set of integers representing the parsed arguments

    Raises:
        ValueError: If the argument is not a valid integer or range
        TypeError: If the argument is not a valid integer or range
    """
    result = set()
    for arg in args:
        result |= set(parse_range(arg))
    return sorted(result)


def parse_range(arg: str) -> list[int]:
    """Parse an argument.

    Accepts a number or a range in the format "number-number" and converts it to a list of numbers.
    1-3 -> [1, 2, 3]

    Args:
        arg (str): Argument to be parsed

    Returns:
        list[int]: List of integers representing the parsed argument

    Raises:
        ValueError: If the argument is not a valid integer or range
        TypeError: If the argument is not a valid integer or range
    """
    match = re.match(r'(\d+)\-(\d+)', arg)
    try:
        if match:
            start = int(match[1])
            end = int(match[2])
            return list(range(start, end + 1))

        return [int(arg)]
    except (ValueError, TypeError) as exc:
        logger.error("Invalid integer format: %s. Must be an integer or a range like '1-3'.", arg)
        raise exc
