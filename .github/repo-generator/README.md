# Chapter repository generator

Creates a new chapter repository from this template when someone fills in the **New chapter repository** issue form.

```
Issue form submitted ──► authorize job
                           ├─ opened/edited by a user with write+ access ──► create job
                           ├─ anyone else ──► "a maintainer will review" comment; waits
                           └─ maintainer adds `create-repo` label ──────────► create job
create job:
  ├─ generate.py renders files from the form (downloads uploads)
  ├─ runs the validate.yml folder check on them
  ├─ gh repo create + git push (REPO_CREATOR_TOKEN)
  └─ comments the result on the issue (closes it on success)
```

Each new issue also produces one **skipped** run in the Actions tab. The form's `new-repo-request` label fires a `labeled` event, which the workflow ignores. This is expected.

## What the new repository contains

- Shared template files copied as-is: `.gitignore`, `.github/workflows/validate.yml`, and the `data/`, `env/` and `src/` READMEs and templates.
- A root `README.md` with the chapter title and a figures table.
- One figure folder (`figXX_YY/`) containing:
  - `README.md`: description, installation steps, output paths, code, data sources and links.
  - `CITATION.cff`
  - `LICENSE`: text from the GitHub licenses API, with the year and copyright holder filled in.
  - `code/code.yml`
  - `data/input_data/input_data.yml`: one entry per input dataset, using the `intermediate_data.yml` schema.
  - `figure/figure.yml`.
  - The files uploaded in the form. The figure README links each uploaded file.

## Uploaded files

Each file field of the form has a destination folder inside the figure folder:

| Form field | Saved to |
|---|---|
| Figure files | `figure/` (the first image becomes the README preview) |
| Code files | `code/` |
| Input data files | `data/input_data/` |
| Intermediate data files | `data/intermediate_data/` |
| Final data files | `data/final_data/` |

- **Folders and many files:** GitHub can't take a folder by drag and drop, and it rejects most source-file types (`.py`, `.R`, `.nc` and so on) as attachments. Zip them and drop the `.zip`.
  - Archives (`.zip`, `.tar.gz`, `.tgz`, `.tar`) are unpacked into the destination folder, and their folder structure is kept.
  - If an archive has a single top-level folder, that folder is dropped: `code.zip` containing `code/plot.py` becomes `code/plot.py`.
- **Safety:** these entries are skipped:
  - paths that would escape the destination (`..` or absolute paths)
  - symlinks
  - `__MACOSX/` and `.DS_Store`
  - files over 100 MB, GitHub's hard limit (files over 50 MB get a warning)
  - anything beyond 1 GB extracted in total
- **Name conflicts:** an upload never overwrites a generated file such as `README.md`, `code/code.yml` or `figure/figure.yml`. It is saved with a `_1` suffix instead, and the issue comment says so.
- **Ignored files:** uploads that match the new repository's `.gitignore` (`*.log`, `build/`, ...) aren't committed. They are listed in the issue comment.
- **Private repositories:** attachments are downloaded without a token first, then with the workflow token. Attachments on a *private* template repository may still fail to download. They are reported in the issue comment so you can add them by hand.

The generator's own files (this folder, the issue form, and `create-chapter-repo.yml`) are not copied.

## One-time setup

1. **Create the labels**:
   ```bash
   gh label create new-repo-request --description "Request for a generated chapter repository"
   gh label create create-repo --color 0e8a16 --description "Maintainer approval: generate the repository"
   ```
2. **Create a token** that can create repositories under the target owner. The workflow's built-in `GITHUB_TOKEN` cannot do this. Use a fine-grained personal access token with these settings:
   - **Resource owner:** the organization (or user) that will own the new repositories.
   - **Repository access:** All repositories.
   - **Permissions:** Administration (read & write), Contents (read & write), Workflows (read & write). Workflows is needed because the new repository includes `validate.yml`.

   For an organization, the organization must allow fine-grained tokens. A GitHub App installation token with the same permissions also works.
3. Save the token as the repository **secret** `REPO_CREATOR_TOKEN`.
4. Optionally set the repository **variable** `TARGET_OWNER` to the organization the repositories should be created in. It defaults to the owner of this repository.

## Usage

1. Open **Issues → New issue → New chapter repository** and fill in the form.
2. **If you have write access** to this repository, the workflow starts as soon as the issue is created.
   **Otherwise** a maintainer reviews the issue and adds the `create-repo` label. Only users with triage access or higher can add labels.
   - This check matters because the repository is public: anyone can open an issue, and the token must not create repositories for them.
3. The workflow comments the new repository's URL and closes the issue.
   - If the form has a problem, it comments the error.
   - Edit the issue to fix it: an edit by a user with write access reruns automatically. Otherwise a maintainer adds `create-repo` again.

## Local dry run

```bash
python .github/repo-generator/generate.py --event event.json --out /tmp/new-repo --meta /tmp/meta
```

`event.json` must contain `{"issue": {"body": "<issue-form markdown>"}}`. Set `TARGET_OWNER`, and optionally set `GH_TOKEN` to avoid the API rate limit when fetching license text.

## Keeping things in sync

- `generate.py`'s `FIELDS` must match the `label:` values in `.github/ISSUE_TEMPLATE/new-chapter-repo.yml`. Issue-form bodies are parsed by their `### <label>` headings.
- The README text comes from `templates/*.md` (`string.Template`, `$name` placeholders).
- The files copied as-is are listed in `COPY_VERBATIM` and `COPY_FIGURE` in `generate.py`. Update those lists when you add shared template files.
