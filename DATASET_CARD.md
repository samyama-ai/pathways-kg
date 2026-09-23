---
license: cc-by-4.0
pretty_name: Pathways Knowledge Graph
tags:
  - knowledge-graph
  - samyama
  - property-graph
  - biology
language:
  - en
size_categories:
  - 100K<n<1M
---

# Dataset Card for `pathways-kg`

**119K nodes. 835K edges. Every human biological pathway, protein interaction, and GO annotation in one graph.**

> Part of the **Samyama** ecosystem. This card describes the dataset; the repository
> holds the loader and source-data specifics.

## Structure

**5 node labels** -- Protein (37,990), GOTerm (51,897), Complex (15,963), Reaction (9,988), Pathway (2,848)

**9 edge types** -- ANNOTATED_WITH (265K), INTERACTS_WITH (228K), PARTICIPATES_IN (140K), CATALYZES (121K), IS_A (59K), COMPONENT_OF (8K), PART_OF (7K), REGULATES (3K), CHILD_OF (3K)

**5 data sources** -- Reactome, STRING v12.0, Gene Ontology, WikiPathways, UniProt (all human, organism 9606)

## Provenance and licence

Apache 2.0 covers the loader. The five sources are CC0 (Reactome, WikiPathways) and
CC BY 4.0 (STRING v12.0, Gene Ontology, UniProt), so **the derived graph is redistributable
under CC BY 4.0** with attribution to all five. See [`DATA-LICENSES.md`](DATA-LICENSES.md).


## Freshness

**Refresh cadence:** No single cadence — the five sources are fetched three
different ways by `etl/download_data.py` (unchanged since the repository's
initial commit, 2026-03-16):
- **Reactome** and **UniProt** are fetched from "current"/live endpoints
  (`reactome.org/download/current/...`, `rest.uniprot.org/uniprotkb/stream`), so
  re-running the loader picks up whatever each source considers current that day.
  Reactome itself releases quarterly; UniProt releases roughly every eight weeks.
- **STRING** is pinned to a named version, **v12.0**, a versioned release STRING
  itself updates roughly every 1-2 years — re-running the loader today still
  fetches v12.0 files, not a newer STRING release, until the pin in
  `etl/download_data.py`/`etl/string_loader.py` is bumped.
- **Gene Ontology** and **WikiPathways** are pinned to dated snapshot URLs:
  `release.geneontology.org/2024-06-17/...` and
  `wikipathways-20240310-gmt-Homo_sapiens.gmt`. GO and WikiPathways both publish
  new releases on a roughly monthly cadence upstream, but this loader will keep
  fetching the 2024-06-17 GO release and the 2024-03-10 WikiPathways release
  until those URLs are edited, regardless of when it's run.

**Data as of:** For GO and WikiPathways specifically, the pinned upstream release
dates above (2024-06-17, 2024-03-10) are the real data vintage — a re-run today
would not move them. For Reactome, STRING and UniProt, the graph's age is bounded
by when the loader was last run against those live/versioned endpoints; the loader
code itself (`etl/download_data.py`) has been unchanged since 2026-03-16
(`13ffe6e`), with `etl/reactome_loader.py` touched once more on 2026-05-27
(`1e9dbd1`, loader fixes, not a source-URL change). There is no record in this
repository of when `make fetch`/the loader was last actually executed against
those live endpoints.

## Reproducing

The loader in this repository rebuilds the graph from the upstream source. See the
README's Quick Start for the snapshot download and the from-source build.

## Known limitations

- Counts here are those stated by the repository README at the time this card was
  written; they are not re-measured by the card.
- Where a field above says *not recorded*, that is a gap in this repository rather
  than a property of the data.

## Citation

Please cite this repository if you use it. See [`CITATION.cff`](CITATION.cff) for
machine-readable metadata (CFF 1.2.0).

```bibtex
@misc{pathways_kg_2026,
  title        = {Pathways Knowledge Graph},
  author       = {Samyama},
  year         = {2026},
  howpublished = {\url{https://git.samyama.ai/Samyama.ai/pathways-kg}}
}
```

**No DOI.** This release has not been deposited to Zenodo, so there is no DOI to
cite. Getting one is open work — it requires a human to make the Zenodo deposit
(KG-06). Also credit the five upstream sources per `DATA-LICENSES.md`: Reactome,
STRING v12.0, Gene Ontology, WikiPathways, UniProt Consortium.

## Links

| | |
|---|---|
| Samyama Graph | [github.com/samyama-ai/samyama-graph](https://github.com/samyama-ai/samyama-graph) |
| The Book | [samyama-ai.github.io/samyama-graph-book](https://samyama-ai.github.io/samyama-graph-book/) |
| Benchmark (100 queries) | [Biomedical Benchmark](https://samyama-ai.github.io/samyama-graph-book/biomedical_benchmark.html) |
| Contact | [samyama.dev/contact](https://samyama.dev/contact) |
