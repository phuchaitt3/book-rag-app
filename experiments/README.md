# Experiments

Records of past runs: the plans, the scripts and the results behind decisions in [docs/adr/](../docs/adr/README.md). They are not part of the app, and CI only lints them.

Many were written when search also ran in Postgres. Since migration 0012 (#625) they do not run against the current code or database schema. To repeat one, check out the commit that added its result. When searching for live code, leave this folder out: `git grep <word> -- . ":!experiments"`.

A new experiment starts from [shared/README.md](shared/README.md): the shared notebook, its setup steps and the measuring helpers.
