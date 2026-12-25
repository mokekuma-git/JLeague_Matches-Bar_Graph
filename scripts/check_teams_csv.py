"""Check that season_map.yaml and the match CSVs name the same clubs.

A league table lists every club in `teams` plus every club in the CSV.  When a
name differs between the two, the table gains a club without a match and the
real one loses its place in the list order.  Editing season_map can cause it,
and so can an official site that changes how it writes a club mid-season, which
is why the daily update runs this as well as CI (#387).

Clubs are counted per table, the way the league view does: shown groups only,
and the away side of an interleague match in its own group (`away_group`).

  1. A table must not hold more clubs than season_map says.  Fewer is fine: a
     schedule may be published in parts, and a club may withdraw or be seeded.
  2. Where season_map lists the clubs, every club in the CSV must be listed.
  3. A club must not appear in two groups, as the opponents in an interleague
     match would without `away_group`.

A season without `group_team_count` whose `team_count` covers all groups (the
World Cup) is only held to that total by the first rule.

Exit code 0 = all checks pass, 1 = error(s) found.

Usage:
    uv run python scripts/check_teams_csv.py
"""
import csv
import sys

import yaml

from check_point_system_csv import CSV_DIR, SEASON_MAP_PATH, resolve_view_types

DEFAULT_GROUP = 'DefaultGroup'


def _group_team_count(comp_data: dict, season_entry: dict, shown: list[str] | None) -> dict[str, int]:
    """Merge group_team_count (season over competition), expanding a single number."""
    merged: dict[str, int] = {}
    for level in (comp_data, season_entry):
        value = level.get('group_team_count') or {}
        merged.update(value if isinstance(value, dict) else dict.fromkeys(shown or [], value))
    return merged


def check_season(comp_data: dict, season_entry: dict, rows: list[dict]) -> list[str]:
    """Compare one season's settings with its CSV rows.

    Args:
        comp_data (dict): The competition's entry in season_map.
        season_entry (dict): The season's entry in season_map.
        rows (list[dict]): The CSV's rows.

    Returns:
        list[str]: What disagrees; empty when nothing does.
    """
    rename = {**(comp_data.get('team_rename_map') or {}),
              **(season_entry.get('team_rename_map') or {})}
    listed = {rename.get(team, team) for team in season_entry.get('teams') or []}
    shown = season_entry.get('shown_groups', comp_data.get('shown_groups'))

    tables: dict[str, set[str]] = {}
    for row in rows:
        home_group = row.get('group') or DEFAULT_GROUP
        away_group = row.get('away_group') or home_group
        for group, team in ((home_group, row['home_team']), (away_group, row['away_team'])):
            if not shown or group in shown:
                tables.setdefault(group, set()).add(rename.get(team, team))
    playing = set().union(*tables.values())

    errors = []
    team_count = season_entry.get('team_count', comp_data.get('team_count')) or len(listed)
    group_team_count = _group_team_count(comp_data, season_entry, shown)
    for group, clubs in sorted(tables.items()):
        limit = group_team_count.get(group, team_count)
        if len(clubs | listed) > limit:
            table = 'the table' if group == DEFAULT_GROUP else f'group {group}'
            errors.append(f'{table} holds {len(clubs | listed)} clubs, not {limit}'
                          f' (listed without a match: {sorted(listed - clubs) or "none"})')
    if listed and playing - listed:
        errors.append(f'in the CSV but not in teams: {sorted(playing - listed)}')
    repeated = sorted(club for club in playing
                      if sum(club in clubs for clubs in tables.values()) > 1)
    if repeated:
        errors.append(f'in more than one group: {repeated}')
    return errors


def check_all() -> tuple[list[str], int]:
    """Check every league season that has a CSV.

    Returns:
        tuple[list[str], int]: The errors found and the number of seasons checked.
    """
    season_map = yaml.safe_load(SEASON_MAP_PATH.read_text(encoding='utf-8'))
    errors, checked = [], 0
    for family_data in season_map.values():
        for comp_key, comp_data in family_data.get('competitions', {}).items():
            for season_key, season_entry in comp_data.get('seasons', {}).items():
                csv_path = CSV_DIR / f'{season_key}_allmatch_result-{comp_key}.csv'
                if ('league' not in resolve_view_types(family_data, comp_data, season_entry)
                        or not csv_path.exists()):
                    continue
                with open(csv_path, encoding='utf-8', newline='') as file:
                    rows = list(csv.DictReader(file))
                checked += 1
                errors += [f'{comp_key}/{season_key}: {error}'
                           for error in check_season(comp_data, season_entry, rows)]
    return errors, checked


def main() -> int:
    errors, checked = check_all()
    for error in errors:
        print(f'FAIL: {error}')
    if errors:
        print(f'\n{len(errors)} season_map × CSV club name error(s) found.')
        return 1
    print(f'Club names agree in all {checked} league seasons.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
