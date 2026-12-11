# サーベイ: ロボット行動ルールの形式検証と Lean 4（2026年12月時点）

[English](survey.md) | 日本語

対象: Graph-as-Policy（GaP）に Lean 4 を導入し、ロボットの行動ルールを数学的厳密さで規定・検証するための先行研究と技術要素。

> 注記: 2026年後半のプレプリントの多くは要旨（abstract）のみ確認した。そのような項目には **[要旨のみ]**、今回出典で確認していない一般知識には **[未確認]** を付ける。

## 1. GaP（Graph-as-Policy）の現状

- 論文: *GaP: A Graph-as-Policy Multi-Agent Self-Learning Harness For Variational Automation Tasks*（[arXiv 2607.05369](https://arxiv.org/abs/2607.05369)）
- コード: [graph-robots/graph-as-policy](https://github.com/graph-robots/graph-as-policy)（本 PoC は commit `e572392` に固定）、スキル集 [open-robot-skills](https://github.com/graph-robots/open-robot-skills)（`752dfbd`）

**方策の表現**
- 方策は `workflow.json`（schema v3）で表す。トップレベルはサブグラフノードと end ノードの2種類。
- サブグラフは tool / script / router / noop ノードからなる DAG。
- 出口ラベル（`success_values` と `on_error`）で次のサブグラフへ遷移する。

**エージェント**
- coordinator → subgraph agent → coder → checkpoint agent の順でグラフを生成する。
- 静的バリデータ（W1–W8, S1–S11, SK1–SK4）の結果を修正ループに戻す。

**安全性の現状**（`docs/source/real-robots/safety.md`）
- あるのは、呼び出し回数ガードと、シミュレーション内でのみ動く Python チェックポイントだけ。
- 作業空間の制限・速度や力の制限・衝突チェックはない。
- スキル契約 `hard_rules` は自然言語で書かれ、`allowed_tools` は実行時に強制されていない。

**論文と公開コードの差**
- 論文の Isaac による試走と自己改善ループは公開 v1 に含まれない。
- 自己改善ループは別リポジトリ `agentic-self-learning` で公開されている（本 PoC では未調査）。

## 2. Lean 4 を用いた先行研究

| 研究 | 概要 | GaP への示唆 |
|---|---|---|
| **LEAP: Lean as Policy**（[2611.36564](https://arxiv.org/abs/2611.36564)）[要旨のみ] | LLM が Lean 4 で「行動族」を書く。物理法則ライブラリと照合し、厳密な区間演算（任意で Lean カーネル）で検査してから実行する。RoboCasa365 / LIBERO-Pro で評価 | 本 PoC と最も近い。仕様の範囲外は保証されない、と著者自身が明記している |
| **LeanSafeHRC**（[2611.37697](https://arxiv.org/abs/2611.37697)）[要旨のみ] | 人とロボットの協働のための Lean 4 実行時安全モニタ。同じ Lean 定義を実行と証明の両方に使う | 本 PoC の「同じ `Mon.step` を静的解析と実行時の両方に使う」設計と同じ発想 |
| **LeanPlan**（[2610.08246](https://arxiv.org/abs/2610.08246)） | LLM がヒューリスティックと「許容的であること」の Lean 証明を同時に出力する | 「成果物と証明を一緒に出す」型の手本 |
| **Qian & Platzer**（[2611.25303](https://arxiv.org/abs/2611.25303)） | 微分動的論理（dL）による ODE 到達可能性の証明を、Lean 4 製の高速チェッカーで検査する | 連続ダイナミクスは dL で証明し、その証書を Lean で検査するという将来の拡張路線 |
| Galois の Lean 制御器（2021, [記事](https://www.galois.com/articles/real-time-robotics-control-in-the-lean-language)） | 倒立振子型ロボットの制御器を Lean 4 で実装（未検証） | Lean はランタイムが重く、マイコンでは動かなかったという教訓 |

## 3. 他の証明支援系・モデル検査系

- **KeYmaera X / ModelPlex / VeriPhy**（dL）: ハイブリッド系の検証で最も成熟している。
  - ModelPlex は、検証済みモデルから実行時モニタを導出する。
  - VeriPhy は、それを CakeML 経由で証明付きのまま機械語にする。
  - 地上ロボットの「formal safety net」に適用例がある（[1903.05073](https://arxiv.org/abs/1903.05073)）。
- **Behavior Tree の検証**
  - Event-B（[2209.14045](https://arxiv.org/abs/2209.14045)）
  - BehaVerify（nuXmv による LTL/CTL 検査、[2611.22403](https://arxiv.org/abs/2611.22403)）
  - stateful BT の形式化（[2411.14165](https://arxiv.org/abs/2411.14165)）
  - Fiacre/Tina（LAAS）
- **Rocq/Coq**: 検証済みのセル分解動作計画（ITP 2025）、ROSCoq（2015）。
- **Isabelle**: IsaVODEs（ODE ベースの CPS 検証）、RoboChart のデッドロックフリー証明。
- **Lean 上の dL 埋め込み**: 見つからなかった。

## 4. Lean 4 の部品

| 用途 | 部品 | PoC での扱い |
|---|---|---|
| JSON 入出力 | `Lean.Data.Json`, `deriving FromJson` | 採用 |
| 決定可能な有理数 | core の `Rat` | 採用（実数の代わり） |
| 時相論理 | LeanLTL（ITP 2025, [2507.01780](https://arxiv.org/abs/2507.01780)） | 不採用。必要な断片が過去時制 LTL だけなので自作し、モニタ正当性まで証明した |
| 遷移系の検証 | Veil（SMT 連携）、Loom（Windows では WSL2 が必要） | 不採用。帰納的不変条件の証明書方式で代替した |
| 決定手続き | `decide`, `bv_decide`, `grind`, `omega` | 証明では `simp` と `omega` 中心 |
| Python 連携 | LeanInteract、PyPantograph、`@[export]` FFI（不安定と明記されている） | `lake exe` と JSON（stdin/stdout）で連携 |

## 5. LLM と Lean

**証明器の性能**
- DeepSeek-Prover-V2: miniF2F 88.9%
- Goedel-Prover-V2: 同 90.4%
- Kimina-Prover: 同 87.7%
- AlphaProof、Aristotle（IMO 2025 の6問中5問）

**vericoding（コードと証明を同時に生成する）**
- Lean の成功率は 27% で、Dafny（82%）や Verus（44%）より大幅に低い（[2509.22908](https://arxiv.org/abs/2509.22908)）。
- AlgoVeri も、Lean の構文と意味論が LLM の障害になると報告している。

**自然言語から仕様への変換**: 対象は主に LTL（CoT-TL、ConformalNL2LTL など）。意図とのずれが残る。

**結論**
- エージェントに大きな証明を書かせるのは時期尚早。
- **ルールはデータとして与え、検査器は一度だけ証明する**（reflection / 証明書方式）のが現実的。
- 仕様（ルール）は人がレビューするべき。

## 6. 実行時検証とシールド

- **Shielding**: LTL 安全仕様から強化学習エージェントの行動を差し替えるシールドを合成する（Alshiekh et al., AAAI 2018, [1708.08611](https://arxiv.org/abs/1708.08611)）。理論付き LTL や連続空間への拡張もある。
- **検証済みモニタ**: Coq の MTL モニタ（OCaml へ抽出）、VeriMon / Vydra（Isabelle）、ModelPlex + VeriPhy。
- **Lean の場合**: コード抽出はなく、証明した定義そのものを C にコンパイルして実行する。この場合、信頼の基盤に Lean のコンパイラとランタイムが含まれる。

## 7. 実務上の制約（設計に反映したもの）

1. **実数と連続ダイナミクス**
   - Mathlib の実数は計算できない。
   - そこで、有理数による厳密な比較（IEEE float を正確に有理数化する）と区間・ボックスで扱う。
   - 連続系の安全性は将来 dL の証書を検査する形で取り込む。
2. **抽象化とのずれ**
   - 証明が保証するのは抽象意味論の範囲だけ。
   - script の中身、知覚の誤差、実機の挙動は、実行時シールドで補う。
3. **信頼の基盤**
   - Lean のカーネル（定理）
   - Lean コンパイラ（`certOK` などを実行するため）
   - 抽象モデルの定義（`Graph.toLTS`）
   - エクスポータ（Python）
   - JSON 連携部分（Python 参照実装との差分テストで補強）
4. **ツールの変化が速い**: Lean は毎月リリースされる。本 PoC では `lean-toolchain` で v4.36.0 に固定。

## 主要リンク

LEAP https://arxiv.org/abs/2611.36564 ・ LeanSafeHRC https://arxiv.org/abs/2611.37697 ・ LeanPlan https://arxiv.org/abs/2610.08246 ・ Qian & Platzer https://arxiv.org/abs/2611.25303 ・ Formal Safety Net https://arxiv.org/abs/1903.05073 ・ BehaVerify https://github.com/verivital/behaverify ・ LeanLTL https://arxiv.org/abs/2507.01780 ・ Veil https://github.com/verse-lab/veil ・ Loom https://reservoir.lean-lang.org/@verse-lab/Loom ・ LeanInteract https://github.com/augustepoiroux/LeanInteract ・ Lean FFI https://lean-lang.org/doc/reference/4.32.1/Run-Time-Code/Foreign-Function-Interface/ ・ Vericoding https://arxiv.org/abs/2509.22908 ・ AlgoVeri https://arxiv.org/abs/2602.09464 ・ Shielding https://arxiv.org/abs/1708.08611
