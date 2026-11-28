# Chapter repository generator

Creates a new chapter repository from this template when someone fills in the **New chapter repository** issue form.

```
Issue form ──► maintainer adds `create-repo` label ──► create-chapter-repo.yml
                                                         ├─ generate.py renders files from the form
                                                         ├─ runs the validate.yml folder check on them
                                                         ├─ gh repo create + git push (REPO_CREATOR_TOKEN)
                                                         └─ comments the result on the issue (closes it on success)
```

## What the new repository contains

- Shared template files copied as-is: `.gitignore`, `.github/workflows/validate.yml`, and the `data/`, `env/` and `src/` READMEs and templates.
- A root `README.md` with the chapter title and a figures table.
- One figure folder (`figXX_YY/`) containing:
  - `README.md`: description, installation steps, output paths, code, data sources and links.
  - `CITATION.cff`
  - `LICENSE`: text from the GitHub licenses API, with the year and copyright holder filled in.
  - `code/code.yml`
  - `data/input_data/input_data.yml`: one entry per input dataset, using the `intermediate_data.yml` schema.
  - `figure/figure.yml`, plus the figure image if it could be downloaded.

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
2. A maintainer reviews the issue and adds the `create-repo` label.
   - Only users with triage access or higher can add labels, which keeps the token from being used by anyone who can open an issue.
3. The workflow comments the new repository's URL and closes the issue. If the form has a problem, it comments the error and removes `create-repo`. Edit the issue, then add the label again.

## Local dry run

```bash
python .github/repo-generator/generate.py --event event.json --out /tmp/new-repo --meta /tmp/meta
```

`event.json` must contain `{"issue": {"body": "<issue-form markdown>"}}`. Set `TARGET_OWNER`, and optionally set `GH_TOKEN` to avoid the API rate limit when fetching license text.

## Keeping things in sync

- `generate.py`'s `FIELDS` must match the `label:` values in `.github/ISSUE_TEMPLATE/new-chapter-repo.yml`. Issue-form bodies are parsed by their `### <label>` headings.
- The README text comes from `templates/*.md` (`string.Template`, `$name` placeholders).
- The files copied as-is are listed in `COPY_VERBATIM` and `COPY_FIGURE` in `generate.py`. Update those lists when you add shared template files.
