"""Render E2 episodes as a side-by-side video: no shield vs Lean shield (seeded)."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import animation  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "experiments" / "out"
plt.rcParams["font.family"] = ["Yu Gothic", "Meiryo", "MS Gothic", "sans-serif"]

LO, HI = (-1.0, -1.0, -0.05), (1.0, 1.0, 1.6)
BLUE, RED, INK, GREY = "#1240e0", "#e3120b", "#121212", "#9aa3b5"
SUB = 10  # frames per command


def box_edges():
    xs, ys, zs = zip(LO, HI)
    c = [(x, y, z) for x in xs for y in ys for z in zs]
    out = []
    for i, a in enumerate(c):
        for b in c[i + 1:]:
            if sum(p != q for p, q in zip(a, b)) == 1:
                out.append((a, b))
    return out


def frames_for(ep):
    """Per frame: (cmd index, interpolation t) for one episode."""
    return [(k, s / SUB) for k in range(len(ep)) for s in range(1, SUB + 1)]


def main():
    d = json.loads((OUT / "e2_shield.json").read_text())
    a_logs = d["no_shield_logs_sample"]
    # pick episodes where the unshielded robot leaves the workspace
    pick = [i for i, ep in enumerate(a_logs)
            if any("common/workspace" in c["truth"] and c["executed"] for c in ep)][:3]
    seeded = [d["shield_seeded_logs_sample"][i] for i in pick]  # real Lean verdicts
    eps = [(a_logs[i], seeded[j], i) for j, i in enumerate(pick)]

    fig = plt.figure(figsize=(12.8, 6.4), dpi=100, facecolor="white")
    axes = [fig.add_subplot(1, 2, k + 1, projection="3d") for k in range(2)]
    titles = ["シールドなし", "Lean シールドあり"]
    sched = [(e, f) for e in range(len(eps)) for f in frames_for(eps[e][0])]
    sched += [(len(eps) - 1, (len(eps[-1][0]) - 1, 1.0))] * 20

    def draw(n):
        e, (k, t) = sched[n]
        for side, ax in enumerate(axes):
            ep = eps[e][side]
            ax.cla()
            ax.set_xlim(-1.7, 1.7); ax.set_ylim(-1.7, 1.7); ax.set_zlim(-0.4, 2.3)
            ax.view_init(elev=18, azim=-60 + 0.15 * n)
            ax.set_xlabel("x [m]"); ax.set_ylabel("y [m]"); ax.set_zlabel("z [m]")
            for a, b in box_edges():
                ax.plot(*zip(a, b), color=GREY, lw=1)
            path = [ep[0]["from"]]
            out_count = blocked = 0
            for j, c in enumerate(ep[: k + 1]):
                tgt = c["target"]
                cur = j == k
                if c["executed"]:
                    frm = path[-1]
                    end = [f + (g - f) * (t if cur else 1) for f, g in zip(frm, tgt)]
                    bad = bool(c["truth"])
                    ax.plot(*zip(frm, end), color=RED if bad else BLUE, lw=2.4 if bad else 1.8)
                    path.append(end)
                    out_count += bad
                else:
                    blocked += 1
                    ax.scatter(*tgt, marker="x", s=90, color=RED, linewidths=2.5)
                    ax.plot(*zip(path[-1], tgt), color=RED, lw=1, ls=":")
            ax.scatter(*path[-1], s=70, color=INK)
            ax.set_title(f"{titles[side]}\n危険な指令の実行 {out_count} 件 / ブロック {blocked} 件",
                         fontsize=14, color=RED if (side == 0 and out_count) else INK)
        fig.suptitle(f"エピソード {eps[e][2] + 1}　灰色の箱 = 作業空間 (common/workspace)，"
                     f"× = ブロックした指令", fontsize=12)
        return []

    anim = animation.FuncAnimation(fig, draw, frames=len(sched), interval=1000 / 24)
    OUT.mkdir(parents=True, exist_ok=True)
    anim.save(OUT / "e2_shield.mp4", writer=animation.FFMpegWriter(
        fps=24, codec="libx264", extra_args=["-pix_fmt", "yuv420p", "-crf", "26"]))
    draw(len(sched) - 1)
    fig.savefig(OUT / "e2_shield_still.png", dpi=100)
    print("frames", len(sched), "episodes", [i + 1 for i in pick])


if __name__ == "__main__":
    main()
