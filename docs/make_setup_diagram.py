"""Схема стенда Wi-Fi CSI (широкий формат, крупные подписи)."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Rectangle
import matplotlib.font_manager as fm

avail = {f.name for f in fm.fontManager.ttflist}
for cand in ("Fira Sans", "DejaVu Sans"):
    if cand in avail:
        plt.rcParams["font.family"] = cand
        break

BLUE, DGRAY, LGRAY, ORANGE = "#1f4e79", "#2f3b44", "#e9eef3", "#c55a11"
fig, ax = plt.subplots(figsize=(10.0, 4.4), dpi=220)
ax.set_xlim(0, 10); ax.set_ylim(0, 4.4); ax.axis("off")

ax.text(0.10, 4.10, "Сначала антенны в IPEX — потом питание", fontsize=12,
        color="#b00020", fontweight="bold")

def board(x, title, port):
    ax.add_patch(FancyBboxPatch((x, 1.42), 1.95, 1.82,
                                boxstyle="round,pad=0.03,rounding_size=0.08",
                                fc="white", ec=BLUE, lw=2.0))
    ax.text(x + 0.975, 2.95, title, ha="center", va="center", fontsize=14,
            color=BLUE, fontweight="bold")
    ax.text(x + 0.975, 2.52, "ESP32-S3 N16R8", ha="center", va="center",
            fontsize=10, color=DGRAY)
    ax.text(x + 0.975, 2.05, port, ha="center", va="center", fontsize=10, color=ORANGE)
    ax.add_patch(Rectangle((x + 0.84, 1.35), 0.27, 0.09, fc=ORANGE, ec="none"))

def antenna(x_conn, d):
    ax.plot([x_conn, x_conn + 0.66 * d], [2.78, 2.78], color=BLUE, lw=2.4)
    xb = x_conn + 0.66 * d
    ax.add_patch(FancyBboxPatch((xb - 0.06, 2.50), 0.12, 0.56,
                                boxstyle="round,pad=0.01,rounding_size=0.03",
                                fc=BLUE, ec=BLUE))
    ax.text(xb, 3.18, "IPEX", ha="center", fontsize=9, color=BLUE)

board(0.12, "TX: csi_send", "USB-C «UART»")
board(7.93, "RX: csi_recv", "USB-C «UART»")
antenna(2.07, +1)
antenna(7.93, -1)

ax.add_patch(FancyBboxPatch((2.70, 1.02), 4.60, 2.32,
                            boxstyle="round,pad=0.02,rounding_size=0.10",
                            fc=LGRAY, ec="#7d8f9d", ls="--", lw=1.1))
ax.text(5.00, 3.10, "прямая видимость", ha="center", fontsize=10,
        color=DGRAY, style="italic")
ax.text(5.00, 2.40, "рука / объект\nмежду антеннами", ha="center", va="center",
        fontsize=12, color=DGRAY)
ax.text(5.00, 1.42, "0,5–1 м · антенны\nпараллельно, одна высота", ha="center",
        va="center", fontsize=9.5, color=DGRAY)

ax.add_patch(FancyBboxPatch((2.70, 0.10), 4.60, 0.52,
                            boxstyle="round,pad=0.02,rounding_size=0.06",
                            fc="white", ec=DGRAY, lw=1.4))
ax.text(5.00, 0.36, "ПК: serial_reader.py  ←  RX", ha="center", va="center",
        fontsize=10.5, color=DGRAY)

ax.add_patch(FancyArrowPatch((1.06, 1.32), (3.10, 0.64), arrowstyle="-", lw=1.8,
                             color=ORANGE, connectionstyle="arc3,rad=0.12"))
ax.text(0.12, 0.92, "USB-C: питание TX", fontsize=9.5, color=ORANGE)
ax.add_patch(FancyArrowPatch((8.94, 1.32), (6.90, 0.64), arrowstyle="-", lw=1.8,
                             color=ORANGE, connectionstyle="arc3,rad=-0.12"))
ax.text(9.88, 0.92, "USB-C: данные CSI", fontsize=9.5, color=ORANGE, ha="right")

plt.tight_layout(pad=0.2)
fig.savefig("/home/stingcorpse/wifi-csi/docs/setup_diagram.png", bbox_inches="tight",
            facecolor="white")
print("saved")
