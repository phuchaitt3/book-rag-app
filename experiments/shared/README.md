# Writing a new experiment

Read this page; you do not need an earlier experiment's scripts. What they share is in this folder.

| File | What it gives you |
|---|---|
| `kernel_template.toml` | The settings file of a Kaggle notebook, to copy |
| `notebook.py.tmpl` | The notebook itself. Do not copy it: the settings file points at it |
| `kaggle_steps.py` | Setup steps: Postgres, the app from its lockfile, Qdrant with a checksum, `sh` |
| `measuring.py` | `say`, `cpu_info`, `percentile`, `percentile_interval`, `summarize` |

## Steps

1. Write the plan first, in `experiments/<name>/`: the question, what is compared, and the rule for reading the result.
2. Write `experiments/<name>/run.py`. It holds only what differs: data, versions, settings, scoring rule. The notebook passes it `--out <folder>`, and `--qdrant-bin <path>` when it asked for Qdrant.
3. On Kaggle only: copy `kernel_template.toml` to `scripts/kaggle_kernels/<name>.toml` (write `_` for `-`) and change the marked lines. Build, push and fetch with `scripts/kaggle_run.py`; its opening text has the commands.
4. Run the smoke kernel before the full one.

## Saving results

Downloaded results are saved into the DVC remote by `scripts/kaggle_run.py` itself (its opening text says when). After it saves one, commit the list it names under `dvc/kaggle/`. A notebook that is run by hand is saved from the zip in your Downloads/kaggle-results folder; do not unzip it there. The saving tool is the owner's private one: without it everything else works and results stay where you downloaded them.

In the notebook, shared files sit beside your script: `import measuring`. To run the script on this machine too, add the folder first:

```python
sys.path.append(str(Path(__file__).resolve().parents[1] / "shared"))
```

In the notebook that folder does not exist, which does no harm.

## When something is missing

- **Another experiment already has the step:** move it here, with a test, in the same pull request. Do not import, pack or copy that experiment's script.
- **Only your experiment needs it** (a model server, say): keep it in your script; `kaggle_steps.sh` runs a command and stops the run if it fails.
- **Reading another experiment's saved data is fine:** questions, vectors, results.
- **Finished experiments stay as they are,** so their results can be repeated.

`apps/api/tests/test_experiment_scripts.py` fails when a new script, or a new settings file, uses another experiment's code. Experiments from before this folder are listed there as exceptions; do not add to the list. The test cannot see code that was copied.

The shared notebook has not run on Kaggle yet. Its tests check that it runs the same commands as the notebook of `qdrant-ships`, which has, so start with the smoke kernel.
