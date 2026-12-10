# 例題

[English](README.md) | 日本語

| 例題 | ロボット | 見どころ |
|---|---|---|
| [mobile_patrol](mobile_patrol/) | 車輪型の移動ロボット（2D ナビゲーション、速度指令） | 立入禁止領域・速度上限・自己位置不明の拒否。静的検査と実行時シールドの両方を、図と動画で見られる |
| GaP 同梱の例題（`vendor/graph-as-policy/examples/`） | Franka アーム（LIBERO、マニピュレーション） | リポジトリ直下の [`gap-lean.yaml`](../gap-lean.yaml) で検査する。`scripts/setup.sh` で取得してから、`gap-lean check vendor/graph-as-policy/examples/libero_quickstart/graph_planner` を実行する |

[![mobile_patrol のシールド動作](mobile_patrol/media/shield_demo.gif)](mobile_patrol/)
