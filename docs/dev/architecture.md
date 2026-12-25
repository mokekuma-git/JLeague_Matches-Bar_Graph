# アーキテクチャ概要

**最終更新**: 2026-11-13
**目的**: リポジトリのディレクトリ構造とデプロイモデルのリファレンス。

---

## ディレクトリ構造

```text
JLeague_Matches-Bar_Graph/
├── frontend/                        # TypeScript フロントエンド (Vite)
│   ├── src/
│   │   ├── matches-app.ts          #   統合Viewエントリポイント
│   │   ├── matches.html            #   HTMLテンプレート (Vite input)
│   │   ├── league-view.ts          #   リーグView lifecycle
│   │   ├── bracket-view.ts         #   トーナメントView lifecycle
│   │   ├── view-bootstrap.ts       #   両View共通の初期化ヘルパ (URL/locale/共有状態)
│   │   ├── matches-orchestration.ts #  初期の大会・シーズン選択の解決
│   │   ├── bracket/                #   ブラケット構築・描画・トポロジー推定
│   │   ├── i18n/                   #   多言語メッセージ
│   │   ├── config/season-map.ts    #   season_map.yaml 読み込み・ユーティリティ
│   │   ├── config/rule-notes.ts   #   ルール説明ノート自動生成 (i18n準備済)
│   │   ├── core/                   #   CSV解析, 勝ち点計算, ソート, 日付ユーティリティ
│   │   ├── graph/                  #   バーグラフ描画, ツールチップ, CSS操作
│   │   ├── ranking/                #   順位表HTML生成, 統計集計
│   │   ├── storage/                #   localStorage 永続化
│   │   ├── types/                  #   型定義 (match, season, config)
│   │   └── __tests__/              #   Vitest テスト
│   ├── e2e/                        #   Playwright E2E テスト
│   ├── playwright.config.ts
│   ├── vite.config.ts              #   ビルド → docs/ に出力
│   └── vitest.config.ts
├── src/                             # Python スクリプト (データ取得・変換)
│   ├── match_utils.py              #   共有ライブラリ (CSV I/O, season_map, 日付計算)
│   ├── set_config.py               #   設定管理 (YAML読み込み)
│   ├── read_jleague_matches.py     #   Jリーグスクレイピング (BS4)
│   ├── read_jfamatch.py            #   JFA JSON API データ取得
│   ├── read_openfootball_wc.py     #   WC2026 日次スコア補完 (openfootball/worldcup.json)
│   └── ...                         #   ACL, WEリーグ, cron生成等
├── config/                          #   YAML設定 (jleague.yaml, jfamatch.yaml, openfootball.yaml等)
├── tests/                           #   pytest テストコード + test_data/
├── docs/                            # GitHub Pages 公開ディレクトリ
│   ├── matches.html, assets/       #   ★ ビルド生成物 (gitignore対象)
│   ├── *.css                       #   スタイル (チームカラー定義含む)
│   ├── csv/                        #   処理済みCSV
│   ├── yaml/                       #   season_map.yaml
│   └── dev/                        #   このディレクトリ (公開開発者向け設計文書)
├── scripts/                         #   CI/CDスクリプト, 運用ユーティリティ
│   ├── check_type_sync.py          #   Python ↔ TS 型同期チェック (CI)
│   ├── check_point_system_csv.py   #   PointSystem ↔ CSV 整合検証 (CI)
│   ├── check_teams_csv.py          #   season_map ↔ CSV チーム名の照合 (CI, 日次更新)
│   ├── fetch_match_detail.py       #   旧試合詳細ページ取得 (1回限り)
│   ├── enrich_match_detail.py      #   試合詳細→延長スコア反映 (1回限り)
│   ├── parse_match_detail.py       #   試合詳細 HTML パーサー
│   └── legacy/                     #   旧データ処理スクリプト + config (1993-2020)
├── .github/workflows/               #   Pages デプロイ, CSV更新, テスト, ビルドチェック
└── pyproject.toml                   #   Python依存 (uv管理)
```

## デプロイモデル

- **GitHub Pages は GitHub Actions 経由** (`deploy-pages.yaml`): main push 時に TS ビルド → `docs/` を artifact としてアップロード → デプロイ
- **公開開始前の失敗は最大3回まで試行する**: 成果物未検出や公開開始APIの一時失敗に対し、10秒・30秒の待機を挟んで再試行する。公開開始済みの試行は再起動せず、公式アクションの状況監視に任せる。成功した試行のURLを公開先として出力し、最後まで成功しなければジョブを失敗にする
- **ワークフローが push する場合はデプロイを明示起動する**: GITHUB_TOKEN による push は
  再帰防止のため他のワークフローを起動しない。CSV を自動更新する `update-match-csv.yaml` /
  `live-update-csv.yaml` は `gh workflow run deploy-pages.yaml` を自分で呼ぶ必要があり、
  これを怠ると CSV は main に載るがサイトには反映されない (#309)
- **ビルド生成物 (`docs/matches.html`, `docs/assets/`) は git 管理外** (`.gitignore` に記載)
- `docs/` 内の CSV, YAML, CSS, `docs/dev/` の設計文書はそのまま git 管理 (直接更新)
- `check-build-artifacts.yaml` が PR 時にビルド生成物の誤コミットを検出
- 終了した天皇杯・ルヴァン・プレミア／プリンスリーグは取得済みCSVから判定し、日次取得を省略する。条件と手動再取得は [終了大会の定期取得停止](cup_reader_completion.md) を参照
- Jユースカップ次ラウンドの着手可能通知は [jyouth_stage_readiness.md](jyouth_stage_readiness.md) を参照
