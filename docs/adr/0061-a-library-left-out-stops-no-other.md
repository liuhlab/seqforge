# 61. A library left out of the pipeline stops no other library

seqforge judges each library on its own but compiles a dataset as a whole, and one library whose
reads fit nothing stops all the others. So it leaves out a library that is refused or that waits for
an answer, and compiles the rest. **The exit code answers for the dataset.** `seqforge run` exits 0
when every library to process is in a Snakefile, and its JSON names the ones left out. With none to
process, it exits 4 if an answer could change that, and 3 if not. The obvious rule, the worst code
of any library, lost because a script reads only the code: in GSE97461, 16 TRAP-seq libraries would
wait for 3 Ribo-seq ones. The price is that a question can go unseen, and a late answer can mean
aligning the dataset again. A library with no **Verdict**, such as one with a broken download, still
stops the dataset, because the fix is certain and going on would align the rest twice. Two older
stops stay: a plate in which one cell's reads contradict the rest, and a **Sample** whose libraries
to process have two chemistries. **The manifest does not depend on a verdict.** It holds every
library whose chemistry, species and sample are known, and `compose` leaves out what the verdict
file does not say to process. It does so by library, because one Sample can have several. A manifest
of the processed libraries alone lost because a longer support list would change the identity of the
same data, which ADR-0004 rules out. The price is a manifest that lists a Ribo-seq library as bulk
RNA-seq, so `compose` stops when the verdict file is missing or out of date. Two species get two
manifests, as two chemistries do, and `--organism` cannot merge them. **`run_id` changes with the
files left out.** Otherwise a library refused later stays in the pipeline on disk. The files are a
fifth component, without the reasons, and only when there are any, so every other dataset keeps its
directory. Writing the list into the recipe, as ADR-0056 does with an intron bound, lost because a
new field moves every directory once, a recipe that names files is no longer a template, and
deleting a line would let a refused library through.

**Status.** Amends ADR-0005 and narrows ADR-0013. No code does this yet.
