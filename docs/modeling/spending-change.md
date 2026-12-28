# Spending change

Status: proposed. This note needs a maintainer's approval before the behavior is built.

## Rule

A Spending change is a life event that adds a named spending item, or changes or stops an
existing one, from its start month. It is for spending that begins later or differs in only one
scenario. It acts only on named spending items.

- **Add.** A new spending item starts in the event's start month with its own id, name, monthly
  amount, growth, and optional end.
- **Change.** An existing item takes the event's monthly amount, growth, and optional end from
  the start month. The item keeps its id and name.
- **Stop.** An existing item spends nothing from the start month onward.

The monthly amount is the item's new level. The item's end is the first month in which it spends
nothing. Without an end, the item continues through the end of the simulation.

### Order of changes

Each item follows the latest Spending change that names it and has started. Changes apply in
order of their resolved start months, whatever their order in the config. A later change
replaces the earlier one from its own start month, and the earlier change does not resume.

A change or stop can name an item in the starting setup or an item that an earlier Spending
change added. Before its first Spending change, an item in the starting setup behaves as
configured there.

### Items that have already stopped

An item has already stopped in a month when its end has been reached or an earlier Spending
change stopped it.

- A change to a stopped item restarts it from the change's start month with the change's
  amount, growth, and end.
- A stop of a stopped item leaves it stopped and has no effect.

### Amount and growth

The monthly amount follows the [future amounts](future-amounts.md) rule. With
`amount_basis: today`, it is scaled on each path by the CPI accumulated before the start month
`s`. With `start_month`, it is used as entered.

The item's growth counts from `s`. In month `m`, growth covers `m - s + 1` months, so the start
month includes one month of growth.

- Fixed growth is `(1 + rate) ** ((m - s + 1) / 12)`.
- Linked growth uses the driver's index through month `m` divided by its index at the start of
  month `s`. Its yearly growth over those months plus the margin is compounded over the same
  months, as in [linked growth](linked-growth.md).

The amount spent in month `m` is the scaled amount times that growth. Optional variation scales
each month's amount around that level and does not carry forward. It uses the same draw source
as the spending item itself, so scenarios that vary the same item share those draws. The event
adds no other random draws.

The amount is spent in the same way as the other spending items.

### Timing

A Spending change can start in month 0, where it applies from the first month. One that starts
after the simulation ends has no effect. The event's own `timing.end` is `null`, because the
change stays in force until a later Spending change or the item's end.

## Sources

- The approved redesign of the life-event primitives, which adds Spending change for spending
  that changes later or in only one scenario.
- The [future amounts](future-amounts.md) and [linked growth](linked-growth.md) notes.
- [ONS consumer price inflation](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23)
  for CPI.

## Parameters

The event type is `spending_change`.

| Key | Used by | Meaning | If left out |
| --- | --- | --- | --- |
| `action` | All | `add`, `change`, or `stop` | Required |
| `item` | All | Id of the new item for `add`, or of an existing item | Required |
| `item_name` | `add` | Label of the new item | Required for `add` |
| `monthly_gbp` | `add`, `change` | Monthly amount, 0 or more | Required for `add` and `change` |
| `growth` | `add`, `change` | Growth setting of the amount, including any variation | Required for `add` and `change` |
| `item_end` | `add`, `change` | First month the item spends nothing, as a month or a timing reference | `null`, meaning no end |
| `amount_basis` | `add`, `change` | `today` or `start_month` | `start_month` |

A key that the chosen action does not use is left out or `null`. Setting it is rejected. An add
or change newly created in the app stores `amount_basis: today`. When the user chooses an item
to change, the app fills in that item's growth and its end, or no end if the item has already
stopped.

```yaml
- id: car_costs
  type: spending_change
  name: Car costs
  timing: {start: 36, end: null}
  config:
    action: add
    item: car
    item_name: Car
    monthly_gbp: 200.0
    growth: {mode: linked, driver: cpi, rate: 0.0}
    item_end: null
    amount_basis: today
```

Each scenario is checked with its own overrides and events. These are rejected with an error
that names the scenario, the event, and the key:

- A change or stop that names an item the scenario does not have, including one removed by an
  override or added by an event the scenario leaves out.
- An add whose `item` id is already used by another spending item.
- Two Spending changes for the same item that start in the same month.
- A change or stop that starts before the add that creates its item.
- An `item_end` that is not after the event's start month.
- A `timing.end` other than `null`.

## Worked examples

Unless stated otherwise, CPI is 3% a year in every month, `amount_basis` is `today`, variation
is off, and amounts are monthly.

- **Add.** A £200 item added at month 12 is scaled to £206. With fixed 6% growth it spends
  £207.00 in month 12 and £218.36 in month 23. Following CPI with no margin, it spends £206.51
  in month 12.
- **Linked margin.** The same £200 item following CPI plus 1% spends £214.24 in month 23.
- **Growth from the start.** CPI rises 10% over months 0 to 11 and 2% over months 12 to 23. A
  £100 item added at month 12 and following CPI plus 1% is scaled to £110 and spends £113.30 in
  month 23.
- **Month 0.** A £200 item added at month 0 and following CPI spends £200.49 in month 0, the
  same as that item in the starting setup.
- **Change.** An item in the starting setup spends £100 with fixed 0% growth. A change at month
  24 to £300 with fixed 5% growth leaves £100 in month 23. The new amount is scaled to £318.27
  and spends £319.57 in month 24 and £334.18 in month 35.
- **Stop.** A stop at month 24 of an item that spends £100 leaves £100 in month 23 and nothing
  from month 24.
- **Item end.** An item added at month 12 with `item_end: 24` spends in months 12 to 23.
- **Later change.** A £200 item is added at month 12. A change at month 36 sets it to £100
  following CPI. It spends £109.54 in month 36. A stop at month 48 ends it from month 48.
- **Restart.** An item in the starting setup ends at month 6. A change at month 24 to £120
  following CPI, with no end, spends nothing in months 6 to 23 and £127.62 in month 24.
- **Stop of a stopped item.** A stop at month 24 of an item that ended at month 6 changes
  nothing.
- **Start-month basis.** With `amount_basis: start_month`, a £200 item added at month 12 and
  following CPI spends £200.49 in month 12.
- **Variation.** With a variation draw of +0.10, the £206.51 level in month 12 becomes £227.16
  for that month.

## Expected effect

Configs without a Spending change are unchanged. Adding an item or raising an amount lowers
wealth by the extra spending and the returns it would have earned. Lowering an amount or
stopping an item raises wealth.

On the synthetic example configs, with 50,000 paths, 120 months, seed 2026, and the estate
charge off, each of these changes on its own moves `end_wealth_p50`, the median wealth at the
end of the simulation in today's money, by:

| Scenario | Baseline `end_wealth_p50` | Add £200 from month 36 | Change Gifts to £150 from month 24 | Stop Gifts from month 24 |
| --- | --- | --- | --- | --- |
| Offer A with income cap | £891,102 | -£18,907 | -£7,460 | +£7,419 |
| Offer A without income cap | £789,834 | -£19,329 | -£7,651 | +£7,797 |
| Offer B with income cap | £805,284 | -£18,876 | -£7,483 | +£7,660 |
| Offer B without income cap | £755,178 | -£19,277 | -£7,735 | +£7,871 |

The added item follows CPI with no margin. Gifts spends £80 a month with no growth in the
example, and its change uses fixed 0% growth. Both amounts use `amount_basis: today`.

## Limits

- Spending change covers named spending items only. Living costs, fixed bills, discretionary
  spending, one-off costs, and savings pots keep their own settings.
- Each event changes one item and sets a new level. A temporary change needs a second event to
  restore the earlier level.
- A change replaces the item's end with its own, so a shared change also replaces an end that a
  scenario overrode.
- Spending moves in whole months and is paid in full each month the item is active.

## Reproducing

The expected effect runs `run_simulation` on `configs/example_household.yaml` and
`configs/example_market.yaml` with 50,000 paths, 120 months, seed 2026, the estate charge off,
and NumPy 2.5.5, and reports `end_wealth_p50`. Each column applies one Spending change to every
scenario. No historical data is used.
