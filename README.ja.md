# gap-lean — Graph-as-Policy の行動ルールを Lean 4 で規定・検証する（PoC）

[English](README.md) | 日本語

[Graph-as-Policy (GaP)](https://github.com/graph-robots/graph-as-policy) は、LLM エージェントが生成した計算グラフでロボットを動かす。そのグラフと実際の挙動が守るべき行動ルールを、Lean 4 で数学的に規定し、次の4つの仕組みで保証する。

1. **静的検証**: 生成されたグラフのすべての実行経路でルールが守られることを、Lean で証明済みの検査器が確認する。違反時は反例パスを返す。
2. **実行時シールド**: すべてのツール呼び出しを同じ Lean モニタに通し、違反する指令は実行させない。
3. **生成時の修正ループ**: Lean の反例パスと修正ヒントを GaP のコード生成エージェントに返す。サブグラフ作成時の再試行と、グラフ全体の再生成の両方で使う。
4. **失敗からの学習**: 失敗トレースから「やってはいけない」ルールの候補を作る。Lean で採否を判定し、人が承認したものを有効にする。成功例と矛盾するルールは削除候補にする。

サーベイは [docs/survey.ja.md](docs/survey.ja.md)、設計・定理・限界は [docs/design.ja.md](docs/design.ja.md) を参照。

## 構成

```
lean/        Lean 4.36 プロジェクト（Mathlib 不要）
  GapLean/Basic.lean    有理数の位置・ボックス、イベント
  GapLean/PastLTL.lean  過去時制 LTL、意味論 Sat、逐次モニタ（正当性定理 Mon.run_v）
  GapLean/Model.lean    抽象グラフと形式的意味論（遷移系）
  GapLean/Check.lean    証明書検査器（certOK_sound / live_sound / missingRoutes_sound）と探索
  GapLean/Rules.lean    ルールのデータ表現と JSON、単調性
  GapLean/Shield.lean   シールドの安全性 shieldRun_safe、実装の正しさ monAllows_eq
  GapLean/Api.lean      check / rules-check / eval-traces / monitor（JSON）
python/gap_lean/       export, lean ブリッジ, validator(LN1-7), feedback, shield, rules, miner, reference, cli
python/gap_lean/packs/ 汎用ルールパック common / manipulation / mobile（ツール名に依存しない）
python/gap_lean/profiles/ プロファイルのテンプレート manipulation / mobile / mobile-manipulator
gap-lean.yaml          このリポジトリ（GaP 同梱例題）用のプロファイル
rules/core/            プロジェクト固有の不変ルール（このリポジトリでは空）
rules/learned/         学習したルール（provisional → active → retired）
examples/mobile_patrol/ 移動ロボットの例題（巡回＋ドッキング、プロファイル付き）
experiments/           評価実験（静的検査・シールド・学習）とレポート
patches/               GaP 本体に入れる場合のフック（任意。通常は install() で足りる）
agent/                 コーディングエージェント向けの利用ガイド
vendor/                GaP (e572392) と open-robot-skills (752dfbd)。scripts/setup.sh で取得
```

## セットアップとテスト

```bash
bash scripts/setup.sh                       # 取得・lake build・uv 環境（GaP は無改変）
cd lean && lake exe gaplean-test            # Lean 側の実行テスト
lake env lean test/Axioms.lean              # 主定理が sorry に依存しないことの確認
cd ../python && .venv/Scripts/python -m pytest -q   # 静的検証・シールド E2E・差分テスト・学習
```

## 使い方

```bash
gap-lean check vendor/graph-as-policy/examples/libero_quickstart/graph_planner
gap-lean feedback vendor/graph-as-policy/examples/cable_ur/graph   # LLM 向けの修正指示
gap-lean mine failure_trace.json --success-traces traces/ok --success-graphs graphs/a graphs/b --propose
gap-lean rules list
gap-lean rules approve learned-pre-xxxx --by alice
gap-lean retirements --success-traces traces/ok
```

## 例題

[examples/mobile_patrol](examples/mobile_patrol/) は移動ロボットの巡回とドッキングの例題です。静的検査で捕まる誤りと、実行時にシールドが止める指令を、図と動画で説明しています。

[![移動ロボット例題：Lean シールドが立入禁止領域・速度超過・位置不明の指令を止める](examples/mobile_patrol/media/shield_demo.gif)](examples/mobile_patrol/)

## 他の GaP プロジェクトで使う

マニピュレーションでも移動ロボットでも、手順は同じ。詳細は [docs/integration.ja.md](docs/integration.ja.md)。

```bash
gap-lean init --profile mobile      # gap-lean.yaml を作る（manipulation / mobile / mobile-manipulator）
gap-lean profile                    # 有効なルールと、束縛が足りず無効なルールを確認
```

```python
import gap_lean
gap_lean.install()                  # GaP を改変せず、検証・修正ループ・実行器フックを有効化
from gap_lean.shield import Shield
shield = Shield.from_profile(wf_dir, initial_pose=pose).attach(executor)   # 実行時シールド
executor.execute(); shield.save_trace("run.json")
```

## サードパーティ

- [Graph-as-Policy](https://github.com/graph-robots/graph-as-policy)（e572392）と [open-robot-skills](https://github.com/graph-robots/open-robot-skills)（752dfbd）は、このリポジトリには含めていません。`scripts/setup.sh` で `vendor/` に取得します。どちらも LICENSE ファイルは Apache License 2.0 です（GaP の NOTICE.md には MIT と書かれています）。
- `patches/` は GaP のファイルに対する差分です。上流と同じライセンス条件に従います（`patches/README.md`）。
- `experiments/` の数値・動画・画像は、すべてこのリポジトリのスクリプトで生成したものです。
