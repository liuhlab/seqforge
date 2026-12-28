# 60. The support list names what seqforge takes, down to the kind of RNA, and everything else stops

An entry with a pipeline says that seqforge can compile a read layout, and almost any library without
a cell barcode has the layout of `bulk-rnaseq`. By their reads alone, 7 of 12 public libraries that
seqforge should refuse compiled as ordinary bulk RNA-seq. So one data file, `support_list.yaml`, names
the **Technology** and the RNA that each line takes, and a species table names the genomes. A method
that nobody thought of stops. The obvious design is the other way round, a list of what to refuse, and
it lost because a method missing from that list would pass as bulk with normal-looking counts. The
price is that seqforge refuses an ordinary method that a line forgets, until a person adds it. A second
file, `technology_names.yaml`, names what is not on the list, so that `10x 5' V(D)J` does not pass as
10x 5'. A row there has no field for a line or an entry: it can stop a library and never let one
through. The lines stay out of `spec.yaml`, because most entries would repeat the same words and the
species have no place there. The species table is also the one place that pairs a species with an
assembly built from a strain of it, so the species check takes `sacCer3` for records that say
*Saccharomyces cerevisiae*, and `kb lint` checks each pair against `liulab-genome`.
