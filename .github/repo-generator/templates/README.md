Chapter $chapter: $chapter_title
====================================
$badges

## Contents

- [Contents](#contents)
- [Getting started](#getting-started)
- [Figures](#figures)
- [Disclaimer](#disclaimer)

## Getting started

This repository holds the code metadata, data provenance and figures for Chapter $chapter of the IPCC Working Group I Contribution to the Seventh Assessment Report.

- Each figure has its own folder (`figXX_YY/`) containing `code/`, `data/`, `figure/`, `README.md`, `CITATION.cff` and `LICENSE`. See the figure's README for how to reproduce it.
- Shared code goes in [`src/`](./src/), environment specifications in [`env/`](./env/), and metadata for datasets that several figures share in [`data/`](./data/).
- Datasets themselves are never committed: `data/` folders hold metadata and access links only.

## Figures

| Figure Folder | Preview | Figure Title |
|---------------|---------|-------------|
$figure_rows

## Disclaimer
Please note that figures in this repository may differ from those in the published version due to the editorial process. The repository contains the latest available versions prior to publication.
