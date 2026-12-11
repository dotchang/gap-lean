# mobile_patrol：移動ロボットの巡回とドッキング

[English](README.md) | 日本語

gap-lean のルールが、マニピュレータ以外のロボットにもプロファイル（`gap-lean.yaml`）1枚で使えることを示す例題です。ロボットは自己位置推定のあと 2 地点を巡回し、充電ドックに戻ります。このとき Lean で証明したルールが、次の2段で効きます。

- **グラフを作った時点（静的検査）:** グラフのどの実行経路でもルールが守られることを証明します。守られない場合は、違反に至る経路（反例）を返します。
- **ロボットが動いている間（実行時シールド）:** 実行時に決まる値を、指令の直前に検査します。

![シールドの動作（5シナリオ）](media/shield_demo.gif)

*GaP の実際の `WorkflowExecutor` でこのグラフを5通り実行したものです。台車の動きはスタブで模擬しています。右側の「許可／拒否」は、Lean のモニタが返した実際の判定です。元の動画（mp4）は [`experiments/out/usage_demo.mp4`](../../experiments/out/usage_demo.mp4) にあります。*

> ツール名（`base.navigate_to` など）は説明用の仮の名前です。GaP には移動ロボット用のコネクタがまだないので、実機で使うときはプロファイルで実際のツール名に対応づけてください。

## グラフ

```mermaid
flowchart LR
  subgraph localize [localize（skill: localizing）]
    direction LR
    l1[base.get_pose] --> l2[lidar.scan]
  end
  subgraph patrol [patrol（skill: navigating）]
    direction LR
    p1["base.navigate_to<br/>wp1 (4, 2)"] --> p2["base.navigate_to<br/>wp2 (4, -3)"]
  end
  subgraph dock [dock（skill: docking）]
    direction LR
    d1["base.navigate_to<br/>(0.5, 0)"] --> d2[lidar.scan] --> d3["base.set_velocity<br/>linear -0.1"] --> d4[base.stop] --> d5[dock.engage]
  end
  START([START]) --> localize
  localize -- localized --> patrol
  patrol -- patrolled --> dock
  dock -- docked --> done(["done: success"])
  localize -- lost --> abort(["abort: failure<br/>recovery: base.stop"])
  patrol -- blocked --> abort
  dock -- failed --> abort

  classDef bad fill:#fde2e1,stroke:#d7261e,color:#7a0e0a;
  class abort bad;
```

地図には、x = 2〜3 m、y = −1〜1 m の箱の形をした立入禁止領域があります（下の図の赤い斜線）。

## ファイル

| ファイル | 内容 |
|---|---|
| [`workflow.json`](workflow.json) | GaP のグラフ（3 サブグラフ、失敗時は `base.stop`） |
| [`gap-lean.yaml`](gap-lean.yaml) | プロファイル：役割名（`motion`、`sense`、`fail_safe` など）と実際のツール名の対応、立入禁止領域、速度の上限、引数から位置と速度を読む方法 |
| [`skills/*/SKILL.md`](skills/) | スキルごとに使ってよいツール（`gap.allowed_tools`）。自動で Lean のルールになります |
| `rules/core`, `rules/learned` | プロジェクト固有のルールと、失敗から学んだルール（最初は空） |

プロファイルの要点：

```yaml
packs: [common, mobile]
groups:
  motion: [base.navigate_to, base.set_velocity]
  sense: [base.get_pose, lidar.scan]
  fail_safe: [base.stop]
params:
  keep_out: [{lo: [2.0, -1.0, -1], hi: [3.0, 1.0, 1]}]
  max_speed: 0.5      # m/s
  max_step: 6.0       # m（1 指令あたり、各軸）
tools:
  base.navigate_to: {position: {arg: goal, fields: [x, y], fill: [0]}}
  base.set_velocity: {qty: {speed: {arg: linear, abs: true}}}
state:
  pose_tool: base.get_pose
  require_initial_pose: true
```

## 試す

```bash
bash scripts/setup.sh          # 初回だけ（Lean のビルドと Python 環境）
cd examples/mobile_patrol
gap-lean profile               # 有効なルール 7 件と、無効なルール 1 件（arm_motion が未設定）
gap-lean check .
```

```text
graph 'mobile_patrol': OK
  proved (9): common/failure-runs-fail-safe, common/sense-before-motion, common/workspace,
    mobile/keep-out-zones, mobile/speed-limit, mobile/yaw-rate-limit,
    skill-allowed-tools:docking, skill-allowed-tools:localizing, skill-allowed-tools:navigating
  liveness: proved
```

## 静的検査：わざと壊すと、どこで捕まるか

`workflow.json` を書き換えて `gap-lean check .` を実行した結果です。どれも [`python/tests/test_profiles.py`](../../python/tests/test_profiles.py) で自動テストしています。

| 書き換え | 捕まえたルール |
|---|---|
| wp2 のゴールを (2.5, 0)（立入禁止領域の中）に | `mobile/keep-out-zones` |
| ドッキング時の速度を `linear: -1.2` に | `mobile/speed-limit` |
| `abort` の recovery を空に | `common/failure-runs-fail-safe` |
| 自己位置推定より先に巡回する | `common/sense-before-motion` |
| wp1 を地図の外 (14, 2) に | `common/workspace` |
| 巡回スキルの中で `dock.engage` を使う | `skill-allowed-tools:navigating` |

拒否されると、違反に至る具体的な経路が返ります。`gap_lean.install()` を呼んでおけば、GaP のコード生成エージェントにも同じ反例が修正指示として渡ります。

```text
graph 'mobile_patrol': REJECTED
  [error] patrol: [LN1] rule mobile/keep-out-zones violated on path: ... -> enter patrol
          -> patrol:base.navigate_to @ ['4', '2', '0'] -> patrol:base.navigate_to @ ['5/2', '0', '0']
  [error] dock: [LN1] rule mobile/speed-limit violated on path: ... -> dock:lidar.scan
          -> dock:base.set_velocity speed=1.2 yaw_rate=0
```

## 実行時シールド：実行時に決まる値を止める

知覚の結果や計算で実行時に決まる値（`$ref`）は、静的検査では分かりません。シールドは、ツールに引数が渡る直前に Lean に問い合わせます。拒否した指令はロボットに送りません。代わりに GaP 自身の失敗経路（`on_error` → `abort` → `base.stop`）に回します。

| | |
|---|---|
| ![A](media/usage_A.png) **A 正常**：すべて許可され、ドッキングに成功 | ![B](media/usage_B.png) **B** 知覚の出力で決まった巡回点 (2.6, 0.4) が立入禁止領域の中 → `mobile/keep-out-zones` で拒否 |
| ![C](media/usage_C.png) **C** 実行時に決まった速度 0.9 m/s（上限 0.5）→ `mobile/speed-limit` で拒否 | ![D](media/usage_D.png) **D** `base.get_pose` を呼び忘れ、現在位置が分からない → `shield/initial-pose-unknown` で拒否 |
| ![E](media/usage_E.png) **E** 観測した現在位置から 7 m 先の目標（1指令の上限 6 m）→ `common/max-step` で拒否 | |

アプリケーションでは、次のように使います。

```python
import gap_lean
from gap_lean.shield import Shield

gap_lean.install()                                   # ./gap-lean.yaml を読む
shield = Shield.from_profile(wf_dir).attach(executor)
executor.execute()
shield.save_trace("run.json")                        # 失敗したら gap-lean mine で禁止ルールを学習
```

動画と図は、次のコマンドで作り直せます。

```bash
cd experiments
../python/.venv/Scripts/python usage_demo.py    # 5 シナリオを GaP の実行器で実行 → out/usage_demo.json
../python/.venv/Scripts/python usage_video.py   # → out/usage_demo.mp4, out/usage_[A-E].png
```

（Linux や macOS では `../python/.venv/bin/python`）

## 自分のロボットに移す

1. `gap-lean init --profile mobile`（台車と腕を両方持つなら `mobile-manipulator`）で、テンプレートから始めます。
2. `groups` と `tools` を、自分のコネクタのツール名と引数に合わせます。`params` には、地図の範囲・立入禁止領域・速度の上限を書きます。
3. `gap-lean profile` で、無効になっているルールを確認します。
4. 既存のグラフに `gap-lean check` をかけます。

詳しくは [docs/integration.ja.md](../../docs/integration.ja.md) を参照してください。
