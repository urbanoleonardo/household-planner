"""Styles of the Models area."""

CSS = """
.hp { --warn: #8a5a00; --warn-soft: #fff4dc; --ok: #1d6b4f; --ok-soft: #e3f2eb; }
.hp-brand:has(+ .hp-areas) { margin-right: 8px; }
.hp-areas { display: flex; gap: 4px; margin-right: auto; }
.hp button.hp-tab {
  border: 1px solid transparent; background: none; border-radius: 8px; padding: 7px 14px;
  min-height: 40px; cursor: pointer; font-weight: 600; color: var(--muted);
}
.hp button.hp-tab[aria-current=page], .hp button.hp-tab[aria-selected=true],
.hp button.hp-tab[aria-pressed=true] {
  background: var(--accent-soft); color: var(--accent); border-color: #c5d7ea;
}
.hp-models {
  display: none; width: 100%; max-width: 1240px; margin: 0 auto; padding: 16px 20px 48px;
  flex-direction: column; gap: 14px; min-width: 0;
}
.hp[data-pane=models] .hp-models { display: flex; }
.hp[data-pane=models] .hp-layout { display: none; }
.hp-mhead { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.hp-mtabs { display: flex; flex-wrap: wrap; gap: 4px; border-bottom: 1px solid var(--line); padding-bottom: 8px; }
.hp-mchips, .hp-mbadges { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.hp .hp-mchips button.hp-tab:not([aria-pressed=true]) { border-color: var(--line); background: var(--surface); }
.hp-mbody { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.hp-mcards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr)); gap: 12px; }
.hp-mcard { justify-content: flex-start; }
.hp-mcard.hp-mfixed { background: #fafbfc; border-style: dashed; }
.hp button.hp-mcard { text-align: left; cursor: pointer; font: inherit; color: inherit; }
.hp button.hp-mcard:hover { border-color: var(--accent); }
.hp-mopen { color: var(--accent); font-weight: 600; font-size: 13px; margin-top: auto; }
.hp-mvalue { font-size: 22px; font-weight: 650; line-height: 1.2; font-variant-numeric: tabular-nums; }
.hp-mnum { font-variant-numeric: tabular-nums; }
.hp-mbadge { font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 99px; background: var(--soft); color: var(--muted); white-space: nowrap; }
.hp-mbadge.hp-pass { background: var(--ok-soft); color: var(--ok); }
.hp-mbadge.hp-warn { background: var(--warn-soft); color: var(--warn); }
.hp-mbadge.hp-fail { background: var(--err-soft); color: var(--err); }
.hp-mbadge.hp-fixed-badge { color: var(--ink); border: 1px dashed #9aa3af; }
.hp-mevidence { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--muted); }
.hp-mbars { display: inline-flex; gap: 2px; align-items: flex-end; }
.hp-mbars i { width: 5px; background: var(--line); border-radius: 1px; }
.hp-mbars i:nth-child(1) { height: 6px; } .hp-mbars i:nth-child(2) { height: 10px; }
.hp-mbars i:nth-child(3) { height: 14px; }
.hp-mbars i.on { background: var(--accent); }
.hp-mnote { background: var(--soft); color: var(--muted); border-radius: 8px; padding: 10px 12px; font-size: 13.5px; overflow-wrap: anywhere; }
.hp-mnote.hp-mhead { align-items: center; }
.hp-mnote.hp-warn { background: var(--warn-soft); color: var(--warn); }
.hp-mnote.hp-fail { background: var(--err-soft); color: var(--err); }
.hp-mskeleton { height: 14px; background: var(--soft); border-radius: 6px; }
.hp-mgrid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.hp-mfacts { display: grid; grid-template-columns: 2fr 1.4fr 1fr 1fr; gap: 12px; margin: 0; }
.hp-mfacts dt { font-size: 12.5px; color: var(--muted); }
.hp-mfacts dd { margin: 0; font-weight: 550; overflow-wrap: anywhere; }
.hp-mlicence { font-weight: 400; margin-top: 4px; }
.hp-mlicence-link { margin-left: 6px; color: var(--accent); text-decoration: underline; }
.hp-mlegend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12.5px; color: var(--muted); }
.hp-mlegend > span { display: inline-flex; align-items: center; gap: 6px; }
.hp-mlegend i { width: 18px; height: 0; border-top: 2px solid var(--ink); flex: none; }
.hp-mlegend i.hp-outer { height: 10px; border: 0; background: #e8f0f8; box-shadow: inset 0 0 0 1px #c9dbee; }
.hp-mlegend i.hp-inner { height: 10px; border: 0; background: #c9dbee; }
.hp-mlegend i.hp-mean { border-top: 2px dashed var(--accent); }
.hp-mlegend i.hp-typical { border-top: 3px solid var(--accent); }
.hp-mlegend i.hp-pess { border-top: 2px dashed var(--err); }
.hp-mlegend i.hp-opt { border-top: 2px dotted var(--ok); }
.hp-mtable { border-collapse: collapse; width: 100%; font-size: 13.5px; font-variant-numeric: tabular-nums; }
.hp-mtable th, .hp-mtable td { padding: 8px; border-bottom: 1px solid var(--line); text-align: right; vertical-align: top; }
.hp-mtable th:first-child { text-align: left; font-weight: 550; }
.hp-mtable thead th { font-size: 12px; color: var(--muted); font-weight: 650; }
.hp-mtable td { white-space: nowrap; }
.hp-mlist { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 8px; }
.hp-mcheck { display: flex; gap: 10px; align-items: flex-start; }
.hp-mcheck .hp-mbadge { flex: none; width: 72px; text-align: center; }
.hp-mcheck > div { min-width: 0; overflow-wrap: anywhere; }
.hp-mused { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; border-bottom: 1px solid var(--line); padding-bottom: 6px; }
.hp button.hp-model-link {
  align-self: flex-start; border: 0; background: none; padding: 2px 0; color: var(--accent);
  font-weight: 600; font-size: 13px; text-decoration: underline; cursor: pointer; text-align: left;
}
.hp-mused button.hp-model-link { align-self: center; }
@media (max-width: 1100px) {
  .hp-mgrid { grid-template-columns: minmax(0, 1fr); }
  .hp-mfacts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 860px) {
  .hp-brand:has(+ .hp-areas) { margin-right: auto; }
  .hp-models { padding: 12px 12px 96px; }
  .hp button.hp-tab { padding: 6px 10px; font-size: 14px; }
  .hp button.hp-model-link { min-height: 40px; }
  .hp-mlicence-link { display: inline-flex; align-items: center; min-height: 40px; margin-left: 0; }
  .hp .hp-mobile { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px; padding-left: 6px; padding-right: 6px; }
  .hp .hp-mobile .hp-btn { padding: 6px 2px; font-size: 14px; }
  .hp-mtable thead { display: none; }
  .hp-mtable tr { display: block; border-bottom: 1px solid var(--line); padding: 6px 0; }
  .hp-mtable th, .hp-mtable td { display: flex; justify-content: space-between; gap: 10px; border: 0; padding: 3px 0; white-space: normal; }
  .hp-mtable td::before { content: attr(data-label); color: var(--muted); text-align: left; flex: none; }
}
"""
