"""The app's palette and styles."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import matplotlib
import seaborn as sns
from matplotlib.colors import to_hex, to_rgb
from nicegui import ui

matplotlib.use("Agg")

ACCENT = "#1f4e79"


def _soften(color: tuple[float, float, float], amount: float = 0.35) -> str:
    """Mix a color with white."""
    r, g, b = to_rgb(color)
    return to_hex((r + (1 - r) * amount, g + (1 - g) * amount, b + (1 - b) * amount))


CB_SOFT: tuple[str, ...] = tuple(_soften(color) for color in sns.color_palette("colorblind"))
"""The scenario palette."""


class _Text(ui.label):
    """A label rendered as any HTML tag."""

    def __init__(self, value: str, tag: str) -> None:
        super().__init__(value)
        self.tag = tag


def box(classes: str = "", tag: str = "div") -> ui.element:
    """Create a plain element with CSS classes."""
    return ui.element(tag).classes(classes)


def text(value: str, classes: str = "", tag: str = "div") -> ui.label:
    """Create a plain element holding text."""
    return _Text(value, tag).classes(classes)


def button(label: str, on_click: Callable[..., Any], classes: str = "") -> ui.label:
    """Create a styled button."""
    return text(label, f"hp-btn {classes}", "button").on("click", on_click)


def dot(color: str | None) -> ui.element:
    """Create a scenario's color dot, or the Shared setup marker for `None`."""
    if color is None:
        return box("hp-dot hp-shared", "span")
    return box("hp-dot", "span").style(f"background: {color}")


CSS = """
:root {
  --bg: #f4f5f7; --surface: #fff; --ink: #1d2430; --muted: #5d6776; --line: #dfe3e8;
  --soft: #f0f2f5; --accent: #1f4e79; --accent-soft: #e8f0f8; --err: #b3261e;
  --err-soft: #fdecea;
}
body {
  margin: 0; background: var(--bg); color: var(--ink); font-size: 15px; line-height: 1.45;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
.nicegui-content { padding: 0; gap: 0; display: block; }
.hp h1, .hp h2, .hp h3 { margin: 0; font-weight: 650; line-height: 1.3; letter-spacing: 0; }
.hp h1 { font-size: 17px; }
.hp h2 { font-size: 18px; }
.hp h3 { font-size: 15px; }
.hp-muted { color: var(--muted); font-size: 13px; }
.hp-top { position: sticky; top: 0; z-index: 20; }
.hp-bar {
  display: flex; align-items: center; gap: 12px; padding: 10px 20px;
  background: var(--surface); border-bottom: 1px solid var(--line);
}
.hp-brand { margin-right: auto; min-width: 0; overflow-wrap: anywhere; }
.hp-slot:empty { display: none; }
.hp-banner {
  display: flex; flex-direction: column; gap: 6px; padding: 10px 20px;
  border-bottom: 1px solid var(--line); background: var(--accent-soft); color: var(--accent);
  overflow-wrap: anywhere;
}
.hp-banner:empty { display: none; }
.hp-banner.hp-error { background: var(--err-soft); color: var(--err); }
.hp-layout { display: grid; grid-template-columns: minmax(320px, 400px) minmax(0, 1fr); }
.hp-pane { padding: 16px 20px 40px; min-width: 0; display: flex; flex-direction: column; gap: 12px; }
.hp { min-height: 100vh; display: flex; flex-direction: column; }
.hp-layout { flex: 1; }
.hp-inputs { background: var(--surface); border-right: 1px solid var(--line); }
.hp button.hp-btn {
  border: 1px solid var(--line); background: var(--surface); color: var(--ink);
  border-radius: 8px; padding: 7px 14px; font-weight: 600; cursor: pointer; min-height: 40px;
}
.hp button.hp-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.hp button:disabled { opacity: .5; cursor: not-allowed; }
.hp button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-list { display: flex; flex-direction: column; gap: 4px; }
.hp button.hp-pick {
  display: flex; align-items: center; gap: 9px; text-align: left; padding: 7px 8px;
  min-height: 40px; border: 1px solid transparent; border-radius: 8px; background: none;
  color: var(--ink); cursor: pointer; overflow-wrap: anywhere;
}
.hp button.hp-pick[aria-pressed=true] {
  background: var(--accent-soft); border-color: #c5d7ea; font-weight: 650;
}
.hp-dot {
  width: 12px; height: 12px; border-radius: 50%; flex: none; display: inline-block;
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, .18);
}
.hp-dot.hp-shared { background: #fff; border: 2px solid var(--muted); box-shadow: none; }
.hp-badge {
  font-size: 11px; font-weight: 600; padding: 1px 7px; border-radius: 99px;
  background: var(--soft); color: var(--muted); white-space: nowrap;
}
.hp-card {
  background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 16px;
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
}
.hp-empty { text-align: center; align-items: center; padding: 48px 20px; }
.hp-empty .hp-btn { margin-top: 8px; }
.hp-table-wrap { overflow-x: auto; max-width: 100%; }
.hp-table { border-collapse: collapse; width: 100%; font-size: 13.5px; }
.hp-table th, .hp-table td {
  padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: right;
  vertical-align: top; white-space: nowrap; font-variant-numeric: tabular-nums;
}
.hp-table thead th { vertical-align: bottom; white-space: normal; min-width: 110px; }
.hp-table tr > :first-child {
  text-align: left; white-space: normal; min-width: 150px; position: sticky; left: 0;
  background: var(--surface); font-weight: 400;
}
.hp-table thead tr > :first-child { font-weight: 650; }
.hp-table tr.hp-group > th {
  background: var(--soft); font-weight: 650; font-size: 12px; color: var(--muted);
  text-transform: uppercase; letter-spacing: .04em; padding: 5px 10px; position: static;
  max-width: none;
}
.hp-group span { position: sticky; left: 10px; display: inline-block; max-width: 70vw; }
.hp-name .hp-dot { margin-right: 6px; }
.hp-mobile, .hp-hint { display: none; }
@media (max-width: 860px) {
  .hp-desktop { display: none !important; }
  .hp-bar { padding: 8px 12px; flex-wrap: wrap; }
  .hp-banner { padding: 10px 12px; }
  .hp-layout { display: block; padding-bottom: 76px; }
  .hp-pane { padding: 12px; }
  .hp-inputs { border-right: 0; min-height: 0; }
  .hp[data-pane=inputs] .hp-results, .hp[data-pane=results] .hp-inputs { display: none; }
  .hp-card { padding: 12px; }
  .hp-hint { display: block; }
  .hp-table tr > :first-child { min-width: 110px; max-width: 130px; }
  .hp-mobile {
    display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px;
    position: fixed; left: 0; right: 0; bottom: 0; z-index: 30; background: var(--surface);
    border-top: 1px solid var(--line); padding: 8px 10px calc(8px + env(safe-area-inset-bottom));
  }
  .hp-mobile .hp-btn { padding: 7px 4px; min-height: 44px; }
  .hp-mobile button.hp-btn[aria-current=page] {
    background: var(--accent-soft); color: var(--accent); border-color: #c5d7ea;
  }
  .hp-table th, .hp-table td { padding: 7px 6px; }
}
"""
