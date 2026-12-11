# 58. A bulk winner asks when a cDNA window repeats beyond its own composition

When a chemistry with no barcode role wins and its sample is not one cell, today only `bulk-rnaseq`,
the resolver asks a human at exit 4 if a window it declares cDNA shows **Unexplained recurrence** at
strength 0.8 or more on the 2,000-read head. Chance is measured on the same head with each base
position shuffled across reads, and the strongest window is the one with the highest strength. A
uniform-base floor lost: real cDNA starts are biased, and at 0.8 it flagged 9 of 150 bulk runs. The
shuffled floor flagged none, a 95% upper bound of 2%, and 1 of 29 hard negatives, a run whose
protocol is the barcoded Microwell-seq; it kept 10 of 31 plate-barcoded positives. A warning tier
from 0.3 to 0.8 lost: it would fire on 9 of 150 bulk runs. The guard triggers review and does not
detect every unknown chemistry: a barcode read never deposited, a pool past a few thousand values, a
barcode at a floating offset, or a barcode inside a 2x150 read passes. Only an operator's
`--assert-chemistry` naming the winner answers the question, at rung 0 on an asserted basis; a
harvested or recipe claim does not, though ADR-0043 lets it break a tie, because a plate-barcoded
paper often names bulk RNA-seq and the question is for a person. A one-cell-per-file winner such as
Smart-seq3 is not scanned: the bar was never measured on one, and a plate would pay a scan per cell.
The bar is re-measured when the read budget moves.
