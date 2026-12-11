# 設計: GaP × Lean 4 による行動ルールの規定と検証

[English](design.md) | 日本語

## 1. 全体像

```
GaP (Python)                                   Lean 4 (lean/, GapLean)
workflow.json ─export.py─▶ 抽象グラフ JSON ─▶ gaplean check   ─▶ LN1..LN7 → ValidationIssue
rules/*.json + SKILL.md(allowed_tools) ─────▶ (Rule = データ、検査器は証明済み)
NodeContext.tool / lean_event_hook ─────────▶ gaplean monitor ─▶ allow / block (ShieldViolation → on_error)
失敗トレース ─miner.py─▶ 候補ルール ─▶ gaplean rules-check ─▶ provisional ─(人が承認)▶ active
成功トレース ─▶ gaplean eval-traces ─▶ 過剰に強いルールの削除候補 ─(人が承認)▶ retired
LN* + 反例パス ─feedback.py─▶ 修正指示 ─▶ GaP の subgraph_agent 再試行 / 再生成時の全エージェント
```

設計原則は次の3つ。

1. **ルールはデータ、検査器は一度だけ証明する。** ルールを追加・学習しても新しい証明は要らない。
2. **探索は信頼しない、検査だけを信頼する。** BFS（未検証）が帰納的不変条件の証明書を作り、証明済みの `certOK` が検査する。
3. **静的解析と実行時で同じ定義を使う。** 過去時制LTLの逐次モニタ `Mon.step` を、グラフとの直積探索と実行時シールドの両方で使う。

## 2. ルール言語

ルールは常に「常に（G）φ」の形で、φ は有限トレース上の過去時制LTL。JSON で書く。

```json
{"id": "common/failure-runs-fail-safe", "status": "core", "scope": "static",
 "formula": {"implies": [
   {"and": [{"kind": "finish"}, {"label": "failure"}]},
   {"since": [{"not": {"kind": "exit"}}, {"group": "fail_safe"}]}]}}
```

**原子命題（1つのイベントについての述語）**
- `tool`, `toolPrefix`, `kind`（enter / tool / exit / finish）
- `sg`, `skill`, `label`, `name`
- `hasPose`, `poseIn`（軸平行ボックス）, `stepWithin`（直前の指令位置から各軸 d 以内）
- `hasQty n`, `qtyIn {name, lo, hi}`（指令のスカラー量。速度・力・角速度など。`lo`/`hi` は省略可）

**演算子**
- 基本: `not`, `and`, `or`, `implies`, `prev`, `since`
- 派生: `once`, `hist`, `sinceEnter`（現在のサブグラフに入ってから一度は成り立った）, `anyTool`

**`status`**
- `core`: 不変。削除できない。
- `active`: 強制する。
- `provisional`: 警告のみ。
- `retired`: 無効。

**`scope`**
- `static` / `both`（既定）: 静的検査と実行時の両方で使う。
- `runtime`: 静的には検査しない。script ノード内部の呼び出し順序のように、抽象モデルでは区別できない性質に使う。

**`local`**（任意、既定 false）
- `true` にすると、サブグラフ作成時の早期検査（§8 ①）でも使う。
- `enter` 以降のイベントしか見ないルール（例: `sinceEnter` を使う）にだけ付ける。最終判定はつねにグラフ全体の検査で行うので、付け忘れても安全性は落ちない。

**プレースホルダ**（Python 側で展開してから Lean に渡す。Lean の検査器と証明には影響しない）
- `{"group": g}`: プロファイルの `groups.g` に並ぶツールの `or`。末尾が `*` のものは `toolPrefix` になる。
- `{"param": p}`: プロファイルの `params.p` の値。
- `{"poseInAny": boxes}`: 箱のリストのどれかに入る。
- 束縛のないプレースホルダを含むルールは無効として報告する（`gap-lean profile`）。

汎用ルールパック（`python/gap_lean/packs/`）とプロファイルの仕組みは [integration.md](integration.ja.md) を参照。

スキルの `allowed_tools` は、`G(skill S ∧ kind=tool → ∨ tool tᵢ)` という core ルールに自動変換される。

## 3. 形式的意味論（`GapLean/Model.lean`）

`Graph.toLTS` が抽象グラフをラベル付き遷移系に変換する。これが GaP 実行器（`gap/runtime/executor.py`）の形式的意味論の**定義**である。近似はいずれも健全な側（実際より多くの実行を含める）に取っている。

- **router と条件辺**: すべての分岐を取り得るとする。
- **script ノード**: 宣言されたツール集合上の任意の列（0回以上）を発行するとする。
  - ツール集合は `ast` で `ctx.tool("...")` を抽出して求める。
  - 抽出できない場合はスキルの `allowed_tools` を使う。この前提が実際に守られることは実行時シールドが保証する。
- **並列サブグラフ（fan-out / join / router / streaming）**: 一本道の先頭ノード列（`seqPrefix`）を順に実行した後、残りのノードのツール集合上の任意の列を発行するとする。
- **例外**: サブグラフ内のどの時点でも起こり得て、`on_error` 出口で抜けるとする。
- **end ノード**: recovery ツールを順に発行してから `finish` に至る。

## 4. 証明した定理（`lake env lean test/Axioms.lean` で確認）

すべて `sorryAx` に依存せず、使っている公理は Lean 標準の `propext`, `Classical.choice`, `Quot.sound` だけ。

| 定理 | 内容 |
|---|---|
| `Mon.run_v` | 逐次モニタの出力が意味論 `Sat` と一致する |
| `Sat_forgetPose`, `certOK_sound_concrete` | 姿勢に依存しないルールでは、抽象トレースでの保証が具体トレースにも成り立つ |
| `certOK_sound` | 証明書が検査を通れば、遷移系のすべての実行トレースで「常に φ」が成り立つ |
| `rankOK_sound`, `live_sound` | 順位証明書が通れば、到達可能などの状態からも end に到達できる（AG EF done） |
| `missingRoutes_sound` | 遷移先が欠けている出口ラベルがなければ、すべての出口ラベルに遷移先がある |
| `Accepts.mono`, `GraphSafe.mono`, `allows_mono` | ルールを追加すると、受理されるグラフと許可される行動は縮むだけ（学習したルールが既存の保証を弱めない） |
| `graphSafe_of_certs` | 強制ルールごとの証明書から、グラフがルール集合全体を満たすことが従う |
| `shieldRun_safe` | シールドを通った実行トレースは、どんな提案列に対しても常にすべてのルールを満たす |
| `monAllows_eq` | シールド実装（モニタ状態の逐次更新）の判定が仕様と一致する |
| `Box.contains_iff` | 有理数ボックスの包含判定の健全性と完全性 |

## 5. 信頼の基盤と限界

**信頼しているもの**
- Lean カーネル（定理の確認）
- Lean コンパイラ（`certOK` / `rankOK` / `Mon.step` のネイティブ実行）
- 意味論の定義 `toLTS`
- エクスポータ `export.py`
- JSON 連携部分

JSON 連携部分とモニタは、独立に書いた Python 参照実装（`reference.py`）と hypothesis で差分テストしている。

**保証の範囲外**
- script や知覚の中身の正しさ
- 実機のダイナミクス
- 仕様（ルール）そのものの妥当性（そのため、学習したルールは人が承認する）

**精度**
- script 内部の呼び出し順序は静的には区別できない（`scope: runtime` で対応）。
- 並列サブグラフは粗く近似している。

## 6. 実行時シールド（`python/gap_lean/shield.py`）

- **差し込み口**
  - `NodeContext.tool` をラップする。これは recovery を含むすべてのツール呼び出しが通る唯一の経路。
  - 実行器の `lean_event_hook` で enter / exit / finish を受け取る。フックは `gap_lean.install()` が GaP を改変せずに差し込む（`patches/gap-lean-hooks.patch` で GaP 本体に入れてもよい）。
- **現在位置の把握**: `initial_pose=`、プロファイルの `state.pose_tool` の戻り値、実行した指令から得る。`state.require_initial_pose: true` なら、位置が不明なうちは位置付きの指令を止める（実験2で見つかった「最初の指令のステップ幅が検査されない」問題への対策）。
- **拒否したとき**
  - `ShieldViolation`（`Exception`）を送出する。
  - GaP はこれを `on_error` に回すので、グラフ自身の失敗経路と recovery が働く。
  - 拒否した指令はロボットに届かない（E2E テストで確認）。
- **ブロックしない事象**: exit と finish は既に起きた事象なので、ブロックせず観測として記録する。
- **姿勢の扱い**: IEEE float を `as_integer_ratio()` で正確に有理数化してから比較する。境界値 1.5 と、その次の float の区別もテストしている。

## 7. 失敗から学ぶ（`python/gap_lean/miner.py`）

**候補の種類**

| 種類 | 内容 | 静的検査の扱い |
|---|---|---|
| A 前提条件 | 成功例で常に先行していたツールが欠けていた | 健全（sound） |
| B 順序 | 成功例では起きない直前関係があった | 健全 |
| C 領域 | 失敗時の指令位置 ± margin | 部分的（実行時に強制） |
| D 禁止 | スキルが成功例で一度も使わないツール | 健全 |

**採用条件（Lean の `rules-check`）**
- 失敗トレースを確かに拒否する（空振りでない）。
- 既知のすべての成功トレースを受理する（過剰に強くない）。
- 既知の成功グラフが、既存ルールと候補を合わせても検証を通る（退行がなく、充足可能）。

**状態の遷移**
- 採用された候補は `provisional` として保存され、警告のみ出す。
- 人が `approve` すると `active` になる。

**削除（`suggest_retirements`）**
- 削除候補にする条件:
  - 成功トレース（observe モードでの実行や、ルール導入前の実行）がそのルールに違反している。
  - またはルールが生成グラフを繰り返し拒否している。
- 削除は人が `retire` で確定する。`core` は削除できない。
- 経緯は `history` と `provenance` に残す。

## 8. 反例をコード生成エージェントに返す（`python/gap_lean/feedback.py`）

`gap_lean.install()` が GaP を改変せずに差し込む（同じ内容を GaP 本体に入れる場合は `patches/gap-lean-feedback.patch`。パッチ版は `GAP_LEAN_RULES` か `GAP_LEAN_CONFIG` を設定したときだけ有効）。

GaP のコード生成には修正ループが2段ある。それぞれに Lean の結果を流す。

| 段 | GaP の場所 | 渡すもの | 検査するルール |
|---|---|---|---|
| ① サブグラフ作成時 | `run_subgraph_agent` の再試行ループ。GaP 自身の構造検査（S1–S11）の直後 | 違反ごとに、ルール ID・説明・反例パス・違反ステップ・修正ヒント | サブグラフ局所のルールのみ |
| ② グラフ全体の再生成時 | `run_codegen` が次の試行を始めるとき | 前回の残存エラー（LN* と GaP 自身のエラーの両方）を整形したもの。`CodegenContext.feedback` 経由で全エージェントの system prompt の先頭に入る | すべてのルール |

①の詳細:
- ここで検査する「サブグラフ局所のルール」は次の2つ。
  - スキルの `allowed_tools`（1イベントだけで決まる性質）。
  - ルール JSON に `"local": true` が付いたもの。作者が「`enter` 以降のイベントしか見ない」（例: `sinceEnter` を使う）と宣言したルール。
- 検査方法: 対象サブグラフを、すべての出口が合成 end（recovery なし）に行く1サブグラフのワークフローに包んで Lean で検査する。
  - その合成 end の `finish` での違反は、グラフの残り次第なので報告しない。
  - `common/sense-before-motion` のような大域ルールは、上流で観測しているかもしれないので、ここでは検査しない（誤検出を避けるため）。
- エラーは同じエージェントに返す。そのエージェントはビルダーの文脈を持ったまま修正できる。

②の詳細:
- パッチ前の GaP は、前回のエラーを渡さずに同じプロンプトで再生成しており、同じ誤りを繰り返しやすかった。
- `CodegenContext.feedback` というフィールドは GaP にもともとあったが、どこからも設定されていなかった。

その他:
- Lean の実行ファイルがない、タイムアウトしたなどの基盤の失敗は、①では無視する。組み立て後の `validate_workflow` が LN0 として報告する。
- 修正指示の例は `gap-lean feedback WORKFLOW` で確認できる。Claude Code から GaP を使う場合も、同じ文面を修正指示として使える。
- テスト（`python/tests/test_feedback.py`）: GaP の実際の `run_codegen` を、応答を固定したスタブ LLM で動かす。次の2つを確認する。
  - ① `allowed_tools` 違反のサブグラフは、反例付きで差し戻され、2回目の応答で通る。
  - ② 失敗 end でグリッパを開かないグラフは、再生成時に全エージェントがルール・反例・修正ヒントを受け取り、2回目の試行で通る。
- 既知の影響: Lean 検査を有効にして GaP 自身の `tests/agent` を走らせると、4件が LN1 で落ちる。テスト用グラフの失敗 end が `go_home` だけでグリッパを開かないためで、ルールどおりの正しい拒否。既定（未設定）では全件通る。

## 9. GaP 同梱例題での検証結果

| 例題 | 結果 | 内容 |
|---|---|---|
| libero_quickstart ×2, real_franka_pick_place, steered_policy ×2 | OK | すべての静的ルールと終了可能性が証明された |
| grocery_fulfillment/sample_generated_graph | **LN2/LN3** | `on_error`（`not_found` / `failed` / `blocked`）に遷移先がない。遷移表のキーは `abort` になっている。例外が起きると recovery が走らず `PipelineError` になる。GaP の既存バリデータでは検出できない |
| cable_ur/graph | **LN1** | 失敗終端 `abort` に recovery がなく、グリッパを開かないまま停止する（`common/failure-runs-fail-safe` に違反） |
| grocery_packing/packing_graph | **LN1** | `perceiving-objects` スキルのサブグラフが、`allowed_tools` にない `sim.check_success` を呼んでいる |

## 10. 今後の課題

1. **修正対象の絞り込み**: 現状、全体検査の LN1 は再生成（全体のやり直し）でしか直せない。反例が通るサブグラフだけを、フィードバック付きで作り直す部分再生成にすれば安くなる。局所ルールの自動判定（`sinceEnter` で守られた式かを構文的に判定する）もあるとよい。
2. **自己学習ループとの接続**: `agentic-self-learning` との接続点を確認し、シミュレーションでの失敗を miner に自動で流す。
3. **連続ダイナミクス**: KeYmaera X / dL の証明証書を Lean で検査する（Qian & Platzer 方式）。速度・力・衝突の安全範囲を扱う。
4. **script 内部の精度**: script 本体の制御フローを解析し、呼び出し順序を静的にも扱えるようにする。
5. **検査の信頼性**: `certOK` をカーネルで評価する（`decide` 相当）モードを用意し、信頼の基盤からコンパイラを外す選択肢を作る。
6. **仕様の作成**: 自然言語の `hard_rules` を LLM で Rule AST に変換し、人がレビューする流れ（P5）。
