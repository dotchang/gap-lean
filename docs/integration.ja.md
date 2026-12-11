# 他の GaP プロジェクトへの導入ガイド

[English](integration.md) | 日本語

gap-lean は、GaP を使う任意のプロジェクトに次の3ステップで組み込める。GaP 本体へのパッチは不要。

1. パッケージを入れ、Lean の検査器をビルドする。
2. プロジェクトに `gap-lean.yaml`（ロボットプロファイル）を置く。
3. 起動時に `gap_lean.install()` を1回呼ぶ。

ルールは「ツール名に依存しない汎用パック」として書かれている。プロファイルが、プロジェクトの実際のツール名・座標の読み方・数値パラメータをそこに対応づける。マニピュレーションでも移動ロボットでも、検査器と証明は同じものを使う。

## 1. 導入

```bash
pip install -e path/to/gap-lean/python          # gap_lean パッケージ（packs と templates を同梱）
(cd path/to/gap-lean/lean && lake build gaplean) # Lean 検査器。場所は GAP_LEAN_EXE か lean_exe: で指定
cd my-gap-project
gap-lean init --profile mobile                   # gap-lean.yaml と rules/{core,learned} を作る
gap-lean profile                                 # 有効なルールと、束縛が足りず無効なルールを表示
```

テンプレートは3種類ある（`python/gap_lean/profiles/`）。

| テンプレート | パック | 想定 |
|---|---|---|
| `manipulation` | common + manipulation | 腕＋グリッパ（GaP 標準の `robot.*` ツール） |
| `mobile` | common + mobile | 車輪型移動ロボット（2D ナビゲーション、速度指令） |
| `mobile-manipulator` | common + manipulation + mobile | 台車＋腕 |

アプリケーション側で行うことは次の1行だけ。

```python
import gap_lean
gap_lean.install()            # ./gap-lean.yaml（または $GAP_LEAN_CONFIG）を読む
```

`install()` は、GaP の4か所を実行時に包む。どれも冪等で、GaP に既にパッチが当たっていればその部分は何もしない。

| 包む場所 | 効果 |
|---|---|
| `validate_workflow` | GaP 自身の検査に LN0–LN7 を追加する。`gap run --validate-only`、`execute()`、コード生成の検証のすべてに効く |
| `WorkflowExecutor._run_subgraph` / `_run_recovery` | enter / exit / finish イベントをシールドに渡す |
| `subgraph_runner._structural_subgraph_errors` | サブグラフ作成時に、局所ルールの違反を反例付きでエージェントに返す |
| `multi_agent._codegen_attempt` | 再生成時に、前回の残存エラーを全エージェントの指示文に入れる |

実行時シールドは次のように使う。

```python
from gap_lean.shield import Shield
shield = Shield.from_profile(wf_dir, initial_pose=robot_pose).attach(executor)
executor.execute(); shield.save_trace("run.json")      # 失敗時は gap-lean mine に渡す
```

`gap_lean.integrate.suspended()` の中では、Lean による追加検査を一時的に止められる（比較実験などに使う）。

## 2. プロファイル `gap-lean.yaml`

```yaml
robot: patrol-bot
packs: [common, mobile]
rules: ./rules                 # core/（プロジェクト固有の不変ルール）と learned/（学習ルール）
skills: [./skills]             # SKILL.md の gap.allowed_tools を自動でルール化
groups:                        # パックが参照する語彙 → 実際のツール名（末尾 * は前方一致）
  motion: [base.navigate_to, base.set_velocity]
  sense: [base.get_pose, lidar.scan]
  fail_safe: [base.stop]
params:                        # パックが参照する数値
  workspace: {lo: [-10, -10, -0.1], hi: [10, 10, 0.1]}
  keep_out: [{lo: [2, -1, -1], hi: [3, 1, 1]}]
  max_speed: 0.5
tools:                         # ツール引数から「位置」と「スカラー量」を読む方法
  base.navigate_to: {position: {arg: goal, fields: [x, y], fill: [0]}}
  base.set_velocity: {qty: {speed: {arg: linear, abs: true}}}
  "*": {position: {arg: [pose, target_pose, goal_pose]}}
state:
  pose_tool: base.get_pose     # この戻り値でシールドの「現在位置」を更新する
  result: {arg: null, fields: [x, y], fill: [0]}
  require_initial_pose: true   # 位置が分かるまで位置付きの指令を止める
disable: []                    # 明示的に無効にするパックルール（レビュー対象）
```

**束縛がないルールは黙って弱めず「無効」として表示する。** パックのルールが参照するグループやパラメータがプロファイルにない場合、そのルールは無効になり、`gap-lean profile` に理由付きで出る。例: 腕のない移動ロボットでは `mobile/stop-before-arm-motion` が `unbound group 'arm_motion'` と表示される。

**位置の読み方（`tools.*.position`）**
- `arg`: 引数名。ドット区切りの経路も使える。複数並べると、最初に見つかったものを使う。
- `field`: その値の中の部分。
- `fields`: 成分の名前の並び（`[x, y]` など）。
- `fill`: 足りない成分を埋める値。2D なら `fill: [0]` で z = 0 にする。
- 何も指定しなければ、GaP の `Se3Pose`（`{"position": [...]}`）と配列 `[x, y, z]` を読む。

**スカラー量（`tools.*.qty`）**
- `{名前: {arg, abs, scale}}` の形で書く。名前は、ルールの `hasQty` / `qtyIn` で使う。
- 静的検査では、リテラルで書かれた値だけを読む（`$ref` の値は読まない）。実行時は実際の引数を読む。

**位置・スカラー量に関する保証の範囲**
- 姿勢やスカラー量に依存しないルールは、静的に証明すると具体的な実行にもそのまま成り立つ（`certOK_sound_concrete`）。
- 依存するルールは、静的にはリテラル値だけを検査し、実行時の値はシールドが強制する（`staticScope: partial-runtime-enforced`）。

**`require_initial_pose`**
- 実験2（実行時シールド）で、各実行の最初の指令がステップ幅の検査をすり抜ける問題が見つかった。これはその対策。
- 現在位置は、次のいずれかでシールドに伝わる: `initial_pose=` を渡す、`state.pose_tool` の戻り値、実行した指令。
- 位置が不明なまま位置付きの指令が来ると、`shield/initial-pose-unknown` として止める。
- 実機では `true` を推奨。

## 3. ルールパック

| ID | 範囲 | 必要な束縛 | 内容 |
|---|---|---|---|
| `common/sense-before-motion` | 静的 | groups `motion`, `sense` | 動作の前に一度は観測する |
| `common/failure-runs-fail-safe` | 静的 | group `fail_safe` | 失敗終了の recovery で安全化動作（グリッパ開放・停止など）を行う |
| `common/workspace` | 静的＋実行時 | param `workspace` | 指令位置は作業空間の箱の中 |
| `common/max-step` | 実行時 | param `max_step` | 連続する指令位置の変化は各軸 `max_step` 以内 |
| `manipulation/plan-before-trajectory` | 実行時 | groups `plan`, `execute_plan` | 軌道実行は、同じ訪問内で計画した後に限る |
| `manipulation/grip-force-limit` | 静的＋実行時 | param `max_grip_force`（＋ qty `grip_force`） | 把持力の上限 |
| `mobile/speed-limit` | 静的＋実行時 | param `max_speed`（＋ qty `speed`） | 並進速度の上限 |
| `mobile/yaw-rate-limit` | 静的＋実行時 | param `max_yaw_rate`（＋ qty `yaw_rate`） | 旋回角速度の上限 |
| `mobile/keep-out-zones` | 静的＋実行時 | param `keep_out`（箱のリスト） | 立入禁止領域を目標にしない |
| `mobile/stop-before-arm-motion` | 静的＋実行時 | groups `base_motion`, `base_stop`, `arm_motion` | 台車を速度指令で動かした後は、停止してから腕を動かす |

この表のほかに、スキルの `allowed_tools` から `skill-allowed-tools:<skill>` が自動で作られる。

**プロジェクト固有のルール**
- `rules/core/*.json` に置く。書式は `docs/design.md` §2 と同じ。
- `{"group": ...}` / `{"param": ...}` / `{"poseInAny": ...}` も使える。
- `status: core` にしたルールは削除できない。

**失敗から学んだルール**（`gap-lean mine`）
- `rules/learned/` に入る。
- 学習器は位置とスカラー量をプロファイル経由で読むので、移動ロボットでもそのまま動く（`tests/test_profiles.py::test_mobile_region_rule_from_failure`）。

**自作パック**
- `python/gap_lean/packs/<名前>/` にルール JSON を置き、プロファイルの `packs:` に名前を書く。
- 例: 屋外ロボット、ドローン（3D の飛行禁止空域、高度上限）、人協働（速度・力の制限を `qty` で表す）。

## 4. 例: 移動ロボット（`examples/mobile_patrol/`）

自己位置推定 → 2 地点の巡回 → ドッキング、の3サブグラフ。失敗終了では `base.stop` を実行する。ツール名は説明用の仮の名前で、実際のコネクタに合わせてプロファイルで対応づける。

```bash
cd examples/mobile_patrol && gap-lean check .    # 9 ルールが証明される
```

`tests/test_profiles.py` は、この例で次のことを確かめている。

| 種類 | 内容 | 結果 |
|---|---|---|
| 静的（変異） | 立入禁止領域内のゴール | `mobile/keep-out-zones` で拒否 |
| 静的（変異） | リテラル速度 1.2 m/s | `mobile/speed-limit` で拒否 |
| 静的（変異） | 停止のない失敗終了 | `common/failure-runs-fail-safe` で拒否 |
| 静的（変異） | 自己位置推定より前の移動 | `common/sense-before-motion` で拒否 |
| 静的（変異） | 地図外のゴール | `common/workspace` で拒否 |
| 静的（変異） | 巡回スキルでドック用ツールを使う | `skill-allowed-tools:navigating` で拒否 |
| 実行時（GaP の実行器） | 実行時に決まる速度（`$ref`）が上限超え | シールドが止め、recovery の `base.stop` に回る |
| 実行時（GaP の実行器） | `base.get_pose` を呼ばずに移動 | `shield/initial-pose-unknown` で止まる。`initial_pose=` を渡せば通る |
| 実行時（GaP の実行器） | `base.get_pose` で得た位置から 9 m 先のゴール | `common/max-step` で止まる |
| 台車＋腕 | 台車の移動中に腕を動かす | `mobile/stop-before-arm-motion` で拒否。`base.stop` の後は許可 |

## 5. 限界

- 幾何は軸平行の箱だけを扱う。多角形の領域や向き（yaw・姿勢）の制約は、箱の組み合わせかスカラー量（`qty`）で近似する。
- 連続ダイナミクス（制動距離、衝突）は扱わない。速度や力は、指令された値の上限として検査する。
- GaP 本体にはまだ移動ロボットのコネクタがない。`examples/mobile_patrol` のツールは仮の名前で、テストはスタブのツールで行っている。
- `install()` は GaP の非公開関数（`_run_subgraph` など）を包むため、GaP の版が変わると追従が必要になる。
  - 長期的には、`patches/gap-lean-*.patch` 相当のフックを GaP 本体に入れてもらうのが望ましい（GaP 本体の該当箇所への差分は合計約 100 行）。
  - 対応を確認した版: GaP `e572392`。
