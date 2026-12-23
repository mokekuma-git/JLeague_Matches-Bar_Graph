# CSV 形式リファレンス

**目的**: `docs/csv/*.csv` のカラム仕様を定義する。試合データ取得スクリプト (`src/read_*.py`) の出力形式であり、フロントエンド (`frontend/src/core/`) の入力形式でもある。

---

## カラム一覧

`match_date, section_no, match_index_in_section, start_time, stadium, home_team, home_goal, away_goal, away_team, status`

- `section_no`: 正の整数 = リーグ/GS の節番号、負の整数 = KO ブラケット深度 (`-1` = 決勝, `-2` = 準決勝, ...)
- `match_index_in_section`: `section_no` 内の 1-indexed 通番。H&A では同一カードが同じ番号を共有し、`leg` で第1戦/第2戦を区別
- `status`: "試合終了" (完了) / "ＶＳ" (未実施)
- `home_goal`/`away_goal`: 空 = 未実施
- `group`: グループ名 (グループ分けがある場合のみ)。交流戦ではホームチームのグループ
- `away_group`: アウェイチームのグループ (省略可能。`group` と異なる交流戦だけに記入)。1試合を1行のまま、勝点などをそれぞれのチームのグループへ計上する
- `home_pk_score`/`away_pk_score`: PK得点 (省略可能。JFA JSONの命名由来)
- `home_score_ex`/`away_score_ex`: 延長戦得点 (省略可能)
- `round`: トーナメントのラウンド名 (省略可能。Tournament View のブラケット構築・ラベル・絞り込みに使用)
- `leg`: H&A の第1戦/第2戦を示す整数 1 or 2 (省略可能。aggregate 合算処理の識別子)
- `match_number`: 公式の試合採番 (省略可能。data.j-league.jpやJFA JSONなどから取得可能な場合に付与)。J1 / J2 / J3 はシーズン終了後にまとめて付与する ([手順](#シーズン終了後の-match_number-付与))
- `timezone`: `start_time` のソースTZ (IANA名。省略可能)。複数TZにまたがる CSV (WC2026 GS等) で per-row 指定。解決順序: 行 `timezone` → season_map `timezone` → 無変換 (現地時刻のまま)。`start_time` は現地 wall-clock のまま据え置き
- `advantage_team`: 引き分け時にリーグ順位の上位優遇を受けるクラブ名 (省略可能)。ホーム・アウェイのいずれかと一致し、`status` が「試合終了」、得点が同数、PK決着が無い場合だけ勝ち抜け判定に使用する。得点・PK列は実際の記録を保持し、ホームという理由で自動付与しない。出典付きの歴史大会の設定は [historical_playoffs.md](./historical_playoffs.md) を参照
- その他付加情報 [`broadcast`, `attendance`]

## シーズン終了後の match_number 付与

J1 / J2 / J3 の日程・結果は jleague.jp から取得しており、試合番号を持たない。全試合が終わったら、J リーグデータサイト (data.j-league.or.jp) の試合番号を `scripts/add_match_number.py` で付ける。節内の並びも同サイトの順に揃える。

1. `config/jleague.yaml` の `season` を次のシーズンへ切り替える。切り替え前に付けると、日次更新が番号のない内容で書き戻す
2. データサイトから元データを取得する。通年の検索は1,500件の上限を超えうるので、大会 (frame) ごとに取得する。シーズンと検索コードの対応は `scripts/legacy/old_matches.yaml` の `frame_seasons`、リーグと frame の対応は `league_frames` に追記する
3. 番号を付ける

```bash
# 26-27 シーズンの例 (検索コード 2026、frame 1 / 2 / 3 = J1 / J2 / J3)
for frame in 1 2 3; do
  uv run python scripts/legacy/read_older2020_matches.py -y 2026 --frame "$frame"
done
uv run python scripts/add_match_number.py --season 26-27
```

未終了の試合が残る場合や、1試合でも番号が見つからない場合は、そのファイルを書き換えずに終了コード1を返す。再実行しても結果は変わらない。得点などの結果は変えないため、`csv_timestamp.csv` は更新しない。

## 関連文書

- `season_map.yaml` 側の `timezone` カスケードは [season_map_design.md §4.5](./season_map_design.md#45-表示タイムゾーン-timezone-の使い方) を参照
- Python ↔ TypeScript の型同期は [design_decisions.md](./design_decisions.md#python--typescript-型同期) を参照
