# dependencies/

The process models the framework runs, at the versions the experiments pin, and the R library that holds the
installed CASSIA package. The framework refuses a model whose version differs from the experiment's pin.

- `R-library/`: R packages; CASSIA is installed here from the pinned commit (the commit is recorded in the
  installed package and checked before every run). Set `TESSERA_AEI_R_LIBRARY` to this folder.
- `pORCHIMIC/`: a clean copy of the ORCHIMIC repository at the pinned version (not open source; never published).

These are the framework's stable copies. Model development happens elsewhere, in separate working copies of
the model repositories; a model change enters the framework only as a new pinned version.

Nothing in this folder is published except this file.
