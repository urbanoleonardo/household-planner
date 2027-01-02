"""Sections of the results that stay folded until opened."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nicegui import ui
from nicegui.events import GenericEventArguments

from app.style import box, text

if TYPE_CHECKING:
    from app.state import AppState

CSS = """
.hp-fold { min-width: 0; overflow-wrap: anywhere; }
.hp-fold > summary {
  display: list-item; list-style: disclosure-closed inside; min-height: 40px; padding: 9px 0;
  font-weight: 650; font-size: 14px; cursor: pointer; color: var(--accent);
}
.hp-fold[open] > summary { list-style-type: disclosure-open; }
.hp-fold > summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-fold-note { display: block; font-size: 13px; font-weight: 400; color: var(--muted); }
.hp-fold-body { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hp-fold.hp-card { padding: 0; gap: 0; }
.hp-fold.hp-card > summary { padding: 12px 16px; color: var(--ink); font-size: 15px; }
.hp-fold.hp-card > .hp-fold-body { padding: 0 16px 16px; }
.hp-fold .hp-fold-body > .hp-card { border: 0; padding: 0; }
.hp-fold.hp-card .hp-fold-body > .hp-card > .hp-topic { display: none; }
"""


@dataclass(frozen=True)
class Fold:
    """A folded section's body, the note in its header, and whether it started open."""

    body: ui.element
    note: ui.label | None
    is_open: bool


def fold(
    state: AppState,
    key: str,
    label: str,
    note: str = "",
    *,
    card: bool = False,
    on_toggle: Callable[[bool], None] | None = None,
) -> Fold:
    """Create a folded section that remembers whether it is open."""
    stored = f"results:{key}"
    is_open = state.open_sections.get(stored, False)

    def toggled(event: GenericEventArguments) -> None:
        state.open_sections[stored] = bool(event.args)
        if on_toggle is not None:
            on_toggle(bool(event.args))

    panel = box("hp-fold hp-card" if card else "hp-fold", "details").mark(f"fold:{key}")
    if is_open:
        panel.props("open")
    panel.on("toggle", toggled, js_handler="(e) => emit(e.currentTarget.open)")
    with panel:
        with text(label, tag="summary"):
            shown = text(note, "hp-fold-note", "span").mark(f"fold-note:{key}") if note else None
        return Fold(box("hp-fold-body"), shown, is_open)
