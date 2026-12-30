"""The verdict on each library of a dataset, and why: the rule, and the file that writes it down.

:mod:`.rule` turns the deciding facts about one library into its verdict. :mod:`.check` has the
file's format and the lists of reasons. It is a package of its own because a dataset without a study
has verdicts too. A passage is written and read as :mod:`..study.claims` has every study file do it.
"""
