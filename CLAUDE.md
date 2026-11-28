# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

A **template** for an IPCC AR7 Working Group I chapter repository ("Chapter 99" is a placeholder). It holds no analysis code or datasets yet, only the folder layout, metadata templates (YAML / CFF) and README skeletons that chapter authors copy and fill in. Most work here means editing Markdown/YAML templates or the CI validation, not writing software. There is no build, lint or test suite.

## Validation (the only CI)

`.github/workflows/validate.yml` runs on every push to `main` and checks every top-level `fig*` directory:

- **Folder name** must match `^fig[0-9]{2}_[0-9]{2}$` (final, e.g. `fig01_03`) or `^fig[0-9]{2}_[a-z0-9_]+$` (temporary descriptive name, e.g. `fig99_surface_temp_anomaly`).
- **Required items** in each folder: `code/`, `data/`, `figure/`, `CITATION.cff`, `README.md`, `LICENSE`.
- The job fails if no `fig*` directory exists at all.

To check locally, run the workflow's `run:` script from the repo root with bash (e.g. extract it into a scratch `.sh` file and run `bash script.sh`). Any new top-level directory starting with `fig` is validated, so don't create scratch folders with that prefix.

## Repository generator

Chapter repositories are generated from an issue form. The pieces are `.github/ISSUE_TEMPLATE/new-chapter-repo.yml`, `.github/workflows/create-chapter-repo.yml` and `.github/repo-generator/`; see that folder's README for setup.

- The workflow triggers on `issues: opened, edited, labeled`.
  - An `authorize` job lets the run proceed when the event sender has write+ permission, checked with the collaborator-permission API. It also proceeds when the `create-repo` label is added, since labeling needs triage access.
  - The `create` job then runs `generate.py` (stdlib-only Python), checks the output with the `validate.yml` script, creates the repository with the `REPO_CREATOR_TOKEN` secret, and comments the result on the issue.
- The repository is public, so `authorize` is the only thing stopping anyone who can open an issue from using the token. Don't remove it.
  - Don't gate on `author_association` either: it shows `NONE` for private org members.
- The issue body is untrusted. It is only read by `generate.py` from the event file, never interpolated into shell commands.
- Coupling to keep in sync:
  - `FIELDS` in `generate.py` must match the issue form's `label:` values.
  - `FOLDER_RES` must match the folder-name regexes in `validate.yml`.
  - `COPY_VERBATIM` and `COPY_FIGURE` list the template files copied into new repositories.
  - `UPLOADS` maps the form's file fields to destination folders. `GENERATED` lists the files that uploads must never overwrite.
- Uploaded attachments, including the contents of zip and tar archives, are committed into the new repository. This is a deliberate exception to the template's "metadata only in `data/`" rule. Path-traversal, size and symlink guards are in `UploadWriter`.
  - README text lives in `.github/repo-generator/templates/`.
- Local dry run: `python .github/repo-generator/generate.py --event event.json --out <dir> --meta <dir>`, with `TARGET_OWNER` set and `event.json` = `{"issue": {"body": "..."}}`.

## Layout and conventions

- **`figXX_YY/`**: one self-contained folder per figure. `fig99_01`, `fig99_02` and `fig99_surface_temp_anomaly` are currently identical example copies. Each contains:
  - `README.md`: figure description, install/run steps, expected output image paths and citation guidance. It ends with a "Checklist Before Finalizing" section that authors delete once it's done.
  - `CITATION.cff`: placeholder metadata (CFF 1.2.0, Apache-2.0), with fields marked `# replace ...`.
  - `code/code.yml`: metadata describing the scripts in `code/` (name, path, description, language, related repos).
  - `data/{input_data,intermediate_data,final_data}/`: **metadata only**, never datasets. `intermediate_data.yml` is the data-source template (dataset name/license, access links, provider contact). `final_data/` currently has only a README; its `.yml` templates were deliberately removed in recent commits.
  - `figure/`: the rendered figure PNG (versioned on purpose; `.gitignore` must not exclude `fig*/figure/*.png`) plus `figure.yml` (currently empty).
- **`data/figsXX_YY_HH_KK_etc/`**: chapter-level data metadata, used **only** when several figures share a dataset or preprocessing. Name it `figs<chapter>_<fig>_<fig>...`. Its inner structure mirrors a figure's `data/` folder.
- **`src/`**: shared code imported or called by figure-level scripts, instead of duplicating it per figure.
- **`env/`**: environment specs for reproducibility (`environment.yml`, `requirements.txt`, `renv.lock`, Makefile, etc.; see the repo2docker config-file conventions).

## Data policy

Large data files must never be committed to this template repository. `data/` folders hold only README/YAML/JSON/MD metadata and access links. `.gitignore` contains a commented block of data-format patterns (`*.nc`, `*.h5`, `*.zarr`, `*.grib`, ...) for chapters to enable.

## Placeholders

The root and figure READMEs and `CITATION.cff` contain placeholders: `YOUR_ZENODO_DOI`, `YOUR_ORG/YOUR_REPO`, `<REPLACE_WITH_YOUR_IMAGE_PATH>`, and example AR6 Chapter 3 Figure 3.4 content. When making the template more consistent, keep these as placeholders unless real values are given.
