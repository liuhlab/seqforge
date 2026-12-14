# 58. A bulk winner asks when a cDNA window repeats beyond its own composition

When a chemistry with no barcode role wins and its sample is not one cell, today only `bulk-rnaseq`,
the resolver asks a human at exit 4 if a window it declares cDNA shows **Unexplained recurrence** at
strength 0.8 or more on the 2,000-read head. Before the scan, a spot (read i of every file) goes
when any read is at least 80% G of its called bases (a two-colour sequencer's blank), and
identical spots collapse to one, so PCR copies do not lower the flank diversity; poly-T stays. A
window's flank starts past a constant stretch that follows it, such as poly-T after a barcode.
Chance is measured on the same head with each base position shuffled across reads, and the
strongest window is the one with the highest strength. A uniform-base floor lost: real cDNA starts
are biased, and at 0.8 it flagged 9 of 150 bulk runs. Re-measured on 2026-12-14 with all three
changes, the scan flags no bulk run, a 95% upper bound of 2%, and 1 of 29 hard negatives, a
barcoded Microwell-seq run; it keeps 13 of 31 plate-barcoded positives, 10
before. The margin is thin: the highest bulk score is 0.79, a 3' tag library with a fixed spacer.
The flank change moved no run across the bar. A warning tier from 0.3 to 0.8 lost: it would fire
on 9 of 150 bulk runs. The guard triggers review and does not detect every unknown chemistry: a
barcode read never deposited, a pool past a few thousand values, or a barcode at a floating offset
passes. Only an operator's `--assert-chemistry` naming the winner answers the question, at rung 0
on an asserted basis; a harvested or recipe claim does not, though ADR-0043 lets it break a tie,
because a plate-barcoded paper often names bulk RNA-seq and the question is for a person. Only a
winner the bar was measured on is scanned, `bulk-rnaseq` alone: a one-cell-per-file winner
such as Smart-seq3 is not, nor is a KB entry without a barcode role added later, until the bar is
measured on its own runs, because a library that repeats more than bulk cDNA would inherit a bar
never set for it. The bar is re-measured when the read budget or the scan moves.
