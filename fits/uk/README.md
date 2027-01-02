# UK historical saved fits

These JSON files are the saved fits for the ordinary Household Planner run. The app also uses
them for an external config folder with no `fits/` folder or an empty one. Each file holds
parameter draws, a source label, and a seed. They are not raw market series.

The public inflation, rate, house-price, and gilt series used to fit them live in `data/`.
The restricted investment series were downloaded outside the repository and are not stored
here. The synthetic Models fits in `app/models/example/fits/` are a separate set labeled
synthetic.

To refresh this set, fit into a folder outside the repository and copy only the JSON fits
back:

```bash
uv run python -m household_planner.fit_all ~/household-planner-data
```
