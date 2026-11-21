"""The recruitment service (v6-C8; Recruitment since chunk 6): the owner's pretrained valuation model, read from
Databricks (or a CSV), kept as a local copy in its own database (recruitment.db), listed, plotted and shortlisted.

It runs on its own (python -m recruitment, port 5001) and imports nothing from the web app: the squad, the sign-up
and the player catalogue come from the web app over signed HTTP calls (recruitment/webapp.py, shared/signing.py).
Nothing outside this package imports the Databricks connector, and the package never trains or runs the model."""
