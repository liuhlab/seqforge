"""The verdict file: what seqforge concludes about each library of a dataset, and why.

:mod:`.check` has the file's format and the lists of reasons. It is a package of its own because a
dataset without a study has verdicts too. A passage is written and read as :mod:`..study.claims`
has every study file do it. No command writes the file yet.
"""
