"""Render out/usage_demo.json (real shield logs from GaP's executor) as a top-down video.

Left: the map (keep-out zone, waypoints, dock) and the simulated robot.
Right: the shield's decisions, in order, as Lean returned them.
Also writes one still per scenario (final frame) for the report.
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import animation  # noqa: E402
from matplotlib.patches import Circle, Rectangle  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
plt.rcParams["font.family"] = ["Yu Gothic", "Meiryo", "MS Gothic", "sans-serif"]
INK, BLUE, RED, GREY, GREEN = "#141a24", "#1f4fd1", "#d7261e", "#a7afbd", "#1d7a46"

TITLE = {
    "A": "A  正常：自己位置推定 → 2 地点を巡回 → ドッキング",
    "B": "B  実行時に決まった巡回点が立入禁止領域の中",
    "C": "C  実行時に決まった速度 0.9 m/s（上限 0.5 m/s）",
    "D": "D  自己位置を取得しないまま移動しようとする",
    "E": "E  最初の巡回点まで 7 m（1 指令の上限 6 m）",
}
MOVE = {"base.navigate_to", "base.set_velocity"}

TITLE_EN = {
    "A": "A  Normal: localise -> patrol 2 waypoints -> dock",
    "B": "B  A waypoint computed at runtime lies in the keep-out zone",
    "C": "C  Speed computed at runtime: 0.9 m/s (limit 0.5 m/s)",
    "D": "D  Moving without ever reading the robot's pose",
    "E": "E  First waypoint 7 m away (limit 6 m per command)",
}
JA = dict(enter="サブグラフ {} に入る", exit="{} を出る（{}）", finish="終了：{}（{}）", obs="位置を観測 ({:g}, {:g})",
          speed=" 速度 {:.2g}", keep="立入禁止\n(keep_out)", dock="ドック", start="開始", blocked="拒否：",
          side="Lean シールドの判定（GaP 実行器の実ログ）", allow="許可", block="拒否", notsent="（ロボットには送られない）",
          ok="結果：成功", ng="結果：シールドが拒否 → GaP の失敗経路へ（recovery で base.stop）", scen="シナリオ %d / %d")
EN = dict(enter="enter subgraph {}", exit="exit {} ({})", finish="finish: {} ({})", obs="pose observed ({:g}, {:g})",
          speed=" speed {:.2g}", keep="keep-out\n(keep_out)", dock="dock", start="start", blocked="blocked: ",
          side="Lean shield decisions (real log from GaP's executor)", allow="allow", block="block",
          notsent=" (never sent to the robot)", ok="Result: success",
          ng="Result: blocked by the shield -> GaP failure path (recovery runs base.stop)", scen="scenario %d / %d")
L = JA
SUFFIX = ""


def num(v):
    return float(Fraction(v))


def label(ev, ok):
    k = ev["kind"]
    if k == "enter":
        return L["enter"].format(ev["sg"])
    if k == "exit":
        return L["exit"].format(ev["sg"], ev["label"])
    if k == "finish":
        return L["finish"].format(ev["name"], ev["label"])
    s = ev["name"]
    if "pose" in ev:
        x, y = (num(v) for v in ev["pose"][:2])
        s += f" ({x:g}, {y:g})"
        if "sg" not in ev:
            return L["obs"].format(x, y)
    for q, v in (ev.get("qty") or {}).items():
        if q == "speed":
            s += L["speed"].format(num(v))
    return ("recovery: " if "sg" not in ev else "") + s


def schedule(sc):
    """Frames: (log index, t in [0,1], robot position)."""
    traj = iter(sc["traj"][1:])
    pos = (sc["traj"][0]["x"], sc["traj"][0]["y"])
    frames = [(-1, 1.0, pos, pos)] * 22
    for i, e in enumerate(sc["log"]):
        ev = e["event"]
        if ev["kind"] == "tool" and e["executed"] and ev.get("name") in MOVE | {"base.stop"}:
            p = next(traj)
            nxt = (p["x"], p["y"])
            n = 16 if nxt != pos else 6
            frames += [(i, (k + 1) / n, pos, nxt) for k in range(n)]
            pos = nxt
        elif not e["executed"]:
            frames += [(i, 1.0, pos, pos)] * 40
        elif ev["kind"] == "finish":
            frames += [(i, 1.0, pos, pos)] * 36
        else:
            frames += [(i, 1.0, pos, pos)] * 5
    return frames


def draw_map(ax):
    ax.set_xlim(-3.6, 5.6); ax.set_ylim(-4.2, 3.2); ax.set_aspect("equal")
    ax.set_xlabel("x [m]"); ax.set_ylabel("y [m]"); ax.grid(color="#e6e8ec", lw=0.8)
    ax.add_patch(Rectangle((2, -1), 1, 2, facecolor="#f7d4d1", edgecolor=RED, hatch="//", lw=1.2))
    ax.text(2.5, -1.25, L["keep"], ha="center", va="top", fontsize=10, color=RED)
    for x, y, n in [(4, 2, "wp1"), (4, -3, "wp2")]:
        ax.add_patch(Circle((x, y), 0.22, fill=False, ec=BLUE, lw=1.5))
        ax.text(x + 0.3, y + 0.25, n, color=BLUE, fontsize=10)
    ax.add_patch(Rectangle((-0.25, -0.45), 0.25, 0.9, facecolor=GREY, edgecolor=INK, lw=1))
    ax.text(-0.12, 0.6, L["dock"], ha="center", fontsize=10)


def render(scenes, path, stills=True):
    fig = plt.figure(figsize=(12.8, 7.2), dpi=100, facecolor="white")
    ax = fig.add_axes([0.05, 0.09, 0.5, 0.78])
    side = fig.add_axes([0.58, 0.09, 0.4, 0.78]); side.axis("off")
    sched = [(s, f) for s, sc in enumerate(scenes) for f in schedule(sc)]
    last = {s: max(n for n, (t, _) in enumerate(sched) if t == s) for s in range(len(scenes))}

    def draw(n):
        s, (i, t, a, b) = sched[n]
        sc = scenes[s]
        ax.cla(); side.cla(); side.axis("off")
        draw_map(ax)
        # trail of executed motion so far
        pts = [(sc["traj"][0]["x"], sc["traj"][0]["y"])]
        for k in range(1, len(sc["traj"])):
            p = (sc["traj"][k]["x"], sc["traj"][k]["y"])
            if p == a:
                break
            pts.append(p)
        cur = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        if pts[-1] != a:
            pts.append(a)
        pts.append(cur)
        ax.plot(*zip(*pts), color=BLUE, lw=2)
        ax.plot(*pts[0], marker="s", color=INK, ms=6)
        ax.text(pts[0][0], pts[0][1] - 0.35, L["start"], ha="center", fontsize=9)
        ax.add_patch(Circle(cur, 0.2, color=INK, zorder=5))
        log = sc["log"][: i + 1] if i >= 0 else []
        for e in log:
            if not e["executed"]:
                ev = e["event"]
                if "pose" in ev:
                    gx, gy = (num(v) for v in ev["pose"][:2])
                    ax.plot([cur[0], gx], [cur[1], gy], ls=":", color=RED, lw=1.6)
                    ax.plot(gx, gy, marker="x", color=RED, ms=16, mew=3)
                note = L["blocked"] + ", ".join(e["violated"])
                ax.text(0.02, 0.03, note, transform=ax.transAxes, color=RED, fontsize=12,
                        bbox=dict(fc="white", ec=RED, boxstyle="round,pad=0.3"), zorder=6)
        ax.set_title((TITLE if L is JA else TITLE_EN)[sc["key"]], fontsize=14, loc="left", color=INK)
        side.text(0, 1.0, L["side"], fontsize=12, weight="bold", va="top")
        rows = [(e, label(e["event"], e["executed"])) for e in log]
        rows = rows[-16:]
        y = 0.93
        for e, txt in rows:
            ok = e["executed"]
            side.text(0, y, L["allow"] if ok else L["block"], fontsize=10.5, va="top",
                      color="white", bbox=dict(fc=GREEN if ok else RED, ec="none", boxstyle="round,pad=0.25"))
            side.text(0.1, y, txt, fontsize=10.5, va="top", color=INK if ok else RED)
            if not ok:
                side.text(0.1, y - 0.033, "  → " + ", ".join(e["violated"]) + L["notsent"],
                          fontsize=9.5, va="top", color=RED)
            y -= 0.053 if ok else 0.086
        if i >= 0 and sc["log"][i]["event"]["kind"] == "finish":
            ok = sc["status"] == "success"
            fig.texts.clear()
            fig.text(0.05, 0.95, L["ok"] if ok else L["ng"],
                     fontsize=13, color=GREEN if ok else RED, weight="bold")
        else:
            fig.texts.clear()
            fig.text(0.05, 0.95, "examples/mobile_patrol  ·  " + L["scen"] % (s + 1, len(scenes)),
                     fontsize=12, color="#5b6474")
        return []

    anim = animation.FuncAnimation(fig, draw, frames=len(sched), interval=1000 / 24)
    anim.save(path, writer=animation.FFMpegWriter(
        fps=24, codec="libx264", extra_args=["-pix_fmt", "yuv420p", "-crf", "27"]))
    if stills:
        for s, n in last.items():
            draw(n)
            fig.savefig(OUT / f"usage_{scenes[s]['key']}{SUFFIX}.png", dpi=80)
    print(path, len(sched), "frames")


if __name__ == "__main__":
    scenes = json.loads((OUT / "usage_demo.json").read_text(encoding="utf-8"))
    import sys

    if "--en" in sys.argv:          # English labels: out/usage_demo_en.mp4, out/usage_[A-E]_en.png
        L, SUFFIX = EN, "_en"
    render(scenes, OUT / f"usage_demo{SUFFIX}.mp4")
