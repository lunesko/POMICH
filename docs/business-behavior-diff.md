# Business Behavior Diff

In a PR targeting main, open **Business Behavior Diff / Compare order behavior**,
then its run summary. It compares the exact PR base and head with the **same**
probe, using separate temporary SQLite databases and synthetic customers.
It does not require production credentials or send Telegram messages.

The pilot covers six observable properties of duplicate order requests,
cancellation and repeated completion. A passing baseline and failing PR is
a regression; failures in both are existing issues. Missing observations
are marked unavailable. This is an informational check; it does not control
the existing deployment workflow. It is not full PostGIS or live integration
coverage. If a branch changes the probe fixture interfaces, update the probe
explicitly rather than interpreting an unavailable observation as a pass.

For a local report with previously captured JSON observations:

    python scripts/business_behavior_diff.py base.json pr.json

Reporter tests: `python -m unittest tests.test_business_behavior_diff_report`.
