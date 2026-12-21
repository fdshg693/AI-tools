# skill-tools CLI reference

> 生成物。手編集しない。生成元: skill-tools 0.28.0。`python -m skill_tools.cli.help_doc --write docs/cli-reference.md` で作り直す（コマンドの説明の正本は各パーサーの help / description / epilog）。

## skill-tools

```text
usage: skill-tools [-h] <command> ...

List, install, update, and remove the Agent Skills registered in ai-tools.yaml and the agent hooks
published by repo-hooks.yaml, list and install the tools in repo-tools.yaml, browse
repo-workflows.yaml, and search the skills. Commands are `skill-tools <group> <verb>`: a group is
a plural noun for things you can count (skills, hooks, tools, workflows, projects) or a singular
one (config, store, index, feedback), and the same verb means the same thing in every group (list:
the catalog; installed: what is managed here; install / update / sync / remove). Only commands
that span groups stand alone: status, doctor, lock, self-update.

positional arguments:
  <command>
    install & manage:
      skills            list, install, update, sync, and remove the skills registered in
                        ai-tools.yaml
      hooks             list, install, update, sync, remove, and upstream the agent hooks in
                        repo-hooks.yaml
      lock              write skill-tools.lock (the skills and hooks this project manages, with
                        versions and hashes) from the managed manifest
      store             inspect and maintain the shared skill store used by --mode link
    browse the source:
      tools             list, install, and reinstall the tools registered in repo-tools.yaml
      workflows         browse purpose-oriented skill workflows
      index             build and search the CLI-only index of skills, hooks, and tools (lexical +
                        embeddings)
    state & setup:
      status            show whether managed skills and hooks are up to date, drifted, or gone
                        (changes nothing)
      doctor            show the settings this device still needs for the skills, hooks, and tools
                        to work (changes nothing)
      projects          show and maintain the ledger of projects skill-tools manages
      config            inspect the resolved configuration
      self-update       update this skill-tools CLI to the latest GitHub version (not for editable
                        installs)
    feedback:
      feedback          save feedback on a skill, tool, workflow, or hook; list it and mark it
                        resolved

options:
  -h, --help            show this help message and exit
```

## skill-tools skills

```text
usage: skill-tools skills [-h] <skills command> ...

Skills registered in the source's ai-tools.yaml. A skill is chosen by canonical ID (the
repo-relative path of its SKILL.md), a unique skill name, or an absolute path / GitHub blob URL of
its SKILL.md. What skill-tools installs is recorded in the scope's manifest
(.skill-tools/manifest.json); update, remove, sync, and status act on that record only.

Scopes: the current directory by default, --project-dir P for another project, --global for the
user-wide location (~/.claude/skills by default), and for some commands --all-projects for every
scope in the projects ledger. Normally the source comes from skill-tools.yaml; --source / --repo /
--github-* / --index-path are overrides for CI and migrations. Configuration:
docs/configuration.md.

positional arguments:
  <skills command>
    list            list deployable skills as source path, name, and file count
    install         install skills selected by source path, unique name, or `self`
    installed       list skills recorded in this project's managed manifest
    update          update skills managed in this project
    sync            make the managed skills match install_skills in the config: install the listed
                    skills that are missing and remove managed skills that are no longer listed
    remove          remove skills recorded in this project's manifest
    adopt           record unmanaged skill directories that are identical to a catalog skill in
                    the manifest, without moving files (see `skills installed --unmanaged`)
    upstream        write skill files edited at the install location back to the local source
                    clone

options:
  -h, --help        show this help message and exit
```

### skill-tools skills list

```text
usage: skill-tools skills list [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                               [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                               [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--with-counts]

Print `source path<TAB>skill name<TAB>file count` for every skill in the catalog; the resolved
source goes to stderr. The source path is the SKILL.md's absolute path for a local source and a
blob URL pinned to the commit for GitHub.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --with-counts         add a column with the number of ledger scopes that manage each skill now
                        (see `skill-tools projects report`)

examples:
  skill-tools skills list
  skill-tools skills list --source local --repo <repo>
  skill-tools skills list --with-counts
```

### skill-tools skills install

```text
usage: skill-tools skills install [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                  [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                  [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                                  [--project-dir PROJECT_DIR | --global] [--dry-run] [--overwrite]
                                  [--target TARGET] [--mode {copy,link}]
                                  skills [skills ...]

Stage the selected skills from the source and copy (or with --mode link, link) them into the
destination, then record them in the manifest. Only files allowed by the bundle policy are copied
(no .venv, no .env; docs/bundle-policy.md).

- An existing directory is left alone unless --overwrite; with --overwrite a copy and a link can
  replace each other.
- --target installs to every named target of `targets` in skill-tools.yaml; --dry-run shows the
  source, canonical ID, target, destination, and the config key that decided it (`config explain`
  shows the layers).
- `self` expands to self_skill, the companion skill of skill-tools; it wins over a catalog skill
  of the same name (pass its canonical ID instead).
- --mode link copies the skill into the shared store once (an existing store entry is reused, not
  updated) and places a link to it (docs/link-mode-and-store.md).
- A skill that exists in the source but is not registered in ai-tools.yaml is reported as such
  (exit 2).
- Installing into a project warns when the same skill is also installed user-wide, managed or not;
  agents may load both copies.
- A project root that is the home directory or above it stops with exit 2; use --global.

positional arguments:
  skills                absolute path, GitHub blob URL, canonical ID, unique name, or `self` (the
                        configured skill-tools companion skill)

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --dry-run             show destinations without copying files
  --overwrite           replace an existing destination skill directory
  --target TARGET       install to configured target name(s), comma-separated
  --mode {copy,link}    copy the skill into the project, or link it to one shared copy in the
                        skill store (default: install_mode from the config, else copy)

examples:
  skill-tools skills install alpha
  skill-tools skills install --target claude,agents alpha
  skill-tools skills install self
  skill-tools skills install --project-dir ../other-project alpha
  skill-tools skills install --global --dry-run alpha
  skill-tools skills install --mode link alpha
  skill-tools skills install --source github --dry-run alpha
```

### skill-tools skills installed

```text
usage: skill-tools skills installed [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                    [--github-owner GITHUB_OWNER]
                                    [--github-repo GITHUB_REPOSITORY] [--github-ref GITHUB_REF]
                                    [--project-dir PROJECT_DIR | --global | --all-projects]
                                    [--json] [--check-lock] [--unmanaged] [--offline]

List the manifest without reading the source, the catalog, or the network. TSV columns:
canonical_id, target ((default) without --target), install_path, source (local paths shown
absolute), mode (copy or link), version ((none) if the skill has none). --json prints the manifest
entries as recorded. A link entry's version is the store entry's version when the link was placed
or last updated here.

--unmanaged instead lists skill directories in the scope's destinations (the default
.claude/skills, every target's destination, per-skill destinations) that the manifest does not
record, and compares each with the catalog skill of the same name: identical, modified (with the
files that differ), unknown (no such catalog skill or unreadable SKILL.md), or store-link (a link
into the store left out of the manifest). Links pointing elsewhere are not followed or listed.
--offline skips the source and reports `unchecked`. Finding some still exits 0. Bring identical
ones under management with `skills adopt`.

--check-lock compares the manifest with skill-tools.lock only and exits 4 on a difference
(docs/lockfile.md).

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all-projects        every scope in the projects ledger (`skill-tools projects list`), one
                        after another; each project's own skill-tools.yaml is read
  --json                write managed entries as JSON
  --check-lock          compare the manifest with skill-tools.lock; list differences and exit 4 if
                        any
  --unmanaged           list skill directories in the destinations that the manifest does not
                        record, and whether each is identical to, a modified copy of, or absent
                        from the catalog (reads the config and the source, so --config / --source
                        ... apply)
  --offline             with --unmanaged: do not read the source; show only names and places

examples:
  skill-tools skills installed --json
  skill-tools skills installed --global
  skill-tools skills installed --unmanaged
  skill-tools skills installed --unmanaged --global --offline
  skill-tools skills installed --check-lock
```

### skill-tools skills update

```text
usage: skill-tools skills update [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                 [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                 [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                                 [--project-dir PROJECT_DIR | --global | --all-projects]
                                 [--dry-run] [--force]
                                 [skills ...]

Update managed entries from the same source they were installed from (a GitHub source re-resolves
the same owner/repository/ref). Skills are chosen by canonical ID, bundle name, or install path;
none means every managed skill.

- An entry whose recorded source differs from the configured one is refused (no silent switch); a
  skill gone from the catalog is warned about and kept.
- An entry whose bundle hashes all match is shown `unchanged` and not rewritten; only a missing
  version is filled into the manifest. Output adds the version, e.g. `1.0.0 -> 1.1.0` or `1.1.0
  (content changed, version not bumped)`.
- Files edited by hand (drift) stop the update and are listed; --force replaces them. Files the
  manifest does not record (.venv/, __pycache__/) are not drift.
- A link entry updates the shared store entry, which changes every project linked to it; the
  output says how many links share it.
- An entry whose directory is gone exits 4: --force reinstalls a copy-mode entry; reinstall a link
  with `skills install --overwrite`, or stop managing it with `skills remove`.
- --all-projects runs it in every ledger scope (docs/projects.md).

positional arguments:
  skills                canonical skill IDs or unique bundle names

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all-projects        every scope in the projects ledger (`skill-tools projects list`), one
                        after another; each project's own skill-tools.yaml is read
  --dry-run             show update targets without copying
  --force               replace drifted managed directories

examples:
  skill-tools skills update --dry-run
  skill-tools skills update alpha
  skill-tools skills update --global
  skill-tools skills update --all-projects --dry-run
```

### skill-tools skills sync

```text
usage: skill-tools skills sync [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                               [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                               [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                               [--project-dir PROJECT_DIR | --global | --all-projects] [--dry-run]
                               [--overwrite] [--force] [--update | --no-update] [--locked]

Treat install_skills in skill-tools.yaml as the wanted list: install the listed skills that are
not managed yet (like `skills install`, with install_mode and no --target) and remove managed
skills that are no longer listed (like `skills remove`). Skills are compared by canonical ID only;
skills already managed are not touched unless --update, and unmanaged directories are never
removed.

- Every check (drift of skills to remove, destinations of skills to add) runs before any change;
  one failure changes nothing (exit 4).
- A missing or empty install_skills, or a selector not in the catalog, exits 2.
- --update (or sync.update: true) also updates the listed managed skills, like `skills update`;
  then --force also overwrites drift of the skills being updated. --no-update overrides
  sync.update once.
- --locked first checks skill-tools.lock against install_skills, the source, and the installed
  skills, and stops with exit 4 on a difference (docs/lockfile.md); not with --update or --global.
- A managed skill whose directory is gone is dropped from the manifest when it is removed, and
  warned about when it stays listed.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all-projects        every scope in the projects ledger (`skill-tools projects list`), one
                        after another; each project's own skill-tools.yaml is read
  --dry-run             show changes without applying
  --overwrite           replace unmanaged directories that already exist at a new skill's
                        destination
  --force               delete drifted managed directories of unlisted skills (with --update, also
                        replace drifted directories of the skills being updated)
  --update, --no-update
                        also update the managed skills that stay listed, like the update command
                        (default: sync.update from the config, false if unset)
  --locked              stop without changes (exit 4) unless skill-tools.lock matches
                        install_skills, the source's bundles, and the skills already installed

examples:
  skill-tools skills sync --dry-run
  skill-tools skills sync
  skill-tools skills sync --update --dry-run
  skill-tools skills sync --locked
  skill-tools skills sync --all-projects
```

### skill-tools skills remove

```text
usage: skill-tools skills remove [-h] [--project-dir PROJECT_DIR | --global] [--dry-run] [--force]
                                 [--keep-files]
                                 [skills ...]

Remove managed skills chosen by canonical ID, bundle name, or install path (none: every managed
skill). Needs no source, catalog, or network.

- Files edited by hand (drift) stop the removal and are listed; --force deletes them. Files the
  manifest does not record are deleted with the directory (a note says so). Directories outside
  the manifest are never searched.
- A link entry removes only the link; the store entry stays until `store gc`.
- An entry whose directory is already gone is dropped from the manifest (`forget ... (directory
  missing)`).
- --keep-files stops managing named copy-mode skills and leaves the files (`forget ... (files
  kept)`): do this before modifying or renaming an installed skill, and drop it from
  install_skills too. Not with --force; link-mode entries are refused (reinstall with --mode copy
  --overwrite first).

positional arguments:
  skills                canonical skill IDs or bundle names

options:
  -h, --help            show this help message and exit
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --dry-run             show directories without removing
  --force               delete drifted managed directories, including unrecorded files
  --keep-files          stop managing the named copy-mode skills but leave their files in place
                        (e.g. before modifying or renaming one); skills must be named

examples:
  skill-tools skills remove alpha --dry-run
  skill-tools skills remove --global alpha
  skill-tools skills remove --keep-files alpha
```

### skill-tools skills adopt

```text
usage: skill-tools skills adopt [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                [--github-ref GITHUB_REF] [--project-dir PROJECT_DIR | --global]
                                [--all] [--target TARGET] [--dry-run]
                                [skills ...]

Record directories that `skills installed --unmanaged` reports as identical in the manifest as
copy-mode entries, with the same hashes, version, and source `skills install` would record; from
then on update, remove, and sync manage them. Files are not moved; only the manifest is written.

- Choose by directory path (scope-relative or from the current directory) or by skill name (every
  matching directory), or --all for every identical one (others are skipped with `skip: ...`).
- If any chosen directory cannot be adopted nothing is recorded: modified and store-link exit 4
  (reinstall with `skills install --overwrite`), unknown exits 2, no match exits 4.
- The target is found from the directory; when none or several targets match, exit 2 and choose
  with --target (`default` = no target).
- A home-directory project root exits 2; adopt ~/.claude/skills with --global.

positional arguments:
  skills                directory path (root-relative, or a path from the current directory) or
                        skill name of an unmanaged skill

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all                 adopt every identical unmanaged skill in the scope
  --target TARGET       target to record when several place the skill in the same directory
                        (`default` = no target)
  --dry-run             show what would be adopted

examples:
  skill-tools skills adopt --dry-run alpha
  skill-tools skills adopt --all
  skill-tools skills adopt --global .claude/skills/alpha
```

### skill-tools skills upstream

```text
usage: skill-tools skills upstream [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                   [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                   [--github-ref GITHUB_REF] [--project-dir PROJECT_DIR |
                                   --global] [--all] [--dry-run] [--force] [--include-new]
                                   [--include-deleted] [--patch [FILE]]
                                   [skills ...]

For skills edited where they are installed, write the changed files back into the skill's
directory in the configured local source (a clone on this machine), and record the new hashes so
the next `skills update` does not stop on drift. Nothing is committed: commit in the source
repository yourself.

A link-mode skill was edited in its skill store copy: that copy is written back and the store
entry's hashes are re-recorded (the project's own entry does not change), so every project linking
to it stays current.

Each recorded file is compared three ways: the installed file, the source file, and the hash
recorded at install. A file changed only here is written; a file already equal to the source is
only re-recorded; a file changed here and in the source (or gone from the source) is a conflict.

- Every chosen skill is planned first; one conflict writes nothing (exit 4). --force writes the
  installed version over the source anyway.
- Files deleted here are skipped unless --include-deleted (SKILL.md is never deleted). New files
  are skipped unless --include-new; files the bundle policy or the source's .gitignore would leave
  out are never added, and files bundled only through an include: in .skill-tools (.env etc.) are
  never written back.
- Only entries installed from the configured local source are written (another source, or a GitHub
  source: exit 3). A skill gone from the catalog exits 2; a missing installed directory or a
  broken link exits 4 (with --all: skipped).
- Files in the source that changed since install are left alone; the next `skills update` brings
  them in. Other projects with a copy of the same skill pick up the change on their next `skills
  update`.
- A write that fails restores the source files it changed. Copy entries and each skill store are
  written in separate steps, each planned again first. The output lists the git repositories
  written to: bump meta.version and commit there.

--patch [FILE] writes nothing to the source or the manifest: it prints (or saves to FILE) a
git-style diff from the skill as installed to the installed files, with paths relative to the
source root, for `git apply` in the source repository or for a `feedback add` body. It works for
any source: a GitHub entry is compared with the commit recorded at install, a local one with its
clone. A file whose original is no longer there (changed in the source since install, or the clone
is gone) is left out as `base unavailable`, and so is a non-UTF-8 file (`binary`); --include-new /
--include-deleted work as above.

positional arguments:
  skills                canonical skill IDs, bundle names, or install paths

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all                 every managed skill in the scope
  --dry-run             show what would be written without writing
  --force               on a conflict, write the installed version over the source file
  --include-new         also add files created at the install location to the source
  --include-deleted     also delete from the source the files deleted at the install location
  --patch [FILE]        write nothing; print the changes as a diff for `git apply`, or save it to
                        FILE (without FILE, put --patch after the skill names)

examples:
  skill-tools skills upstream --dry-run alpha
  skill-tools skills upstream alpha
  skill-tools skills upstream --all --include-new
  skill-tools skills upstream --global alpha
  skill-tools skills upstream alpha --patch > alpha.patch
  skill-tools skills upstream --patch alpha.patch --all
```

## skill-tools hooks

```text
usage: skill-tools hooks [-h] <hooks command> ...

Agent hooks from the hook catalog that the source's repo-hooks.yaml points to, for claude, codex,
cursor, antigravity, copilot, and kilo. install copies the hook files and adds the agent's
registration (.claude/settings.json, .codex/hooks.json, ...); the same manifest as skills records
them, and the verbs mean what they mean for `skills`. Install paths, registration files, the
runner, and --global locations: docs/hooks.md.

positional arguments:
  <hooks command>
    list           list hooks as hook id, supported agents, and summary
    install        copy hooks into this project (or with --global the user-wide location) and
                   register them for the chosen agents
    installed      list hooks recorded in this project's managed manifest
    update         update hooks managed in this project (or with --global, user-wide)
    sync           make the managed hooks match hooks.install in the config: install the listed
                   hooks that are missing and remove managed hooks that are no longer listed
    upstream       carry fixes made to installed hook files back to the hook sources in the local
                   source clone, and rebuild
    remove         remove hooks managed in this project (or with --global, user-wide)

options:
  -h, --help       show this help message and exit
```

### skill-tools hooks list

```text
usage: skill-tools hooks list [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                              [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                              [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                              [--agent {claude,codex,cursor,antigravity,copilot,kilo}] [--all]
                              [--json]

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --agent {claude,codex,cursor,antigravity,copilot,kilo}
                        only show hooks available for this agent
  --all                 also show hooks marked distributable: false (repository-only)
  --json                write hooks as JSON

examples:
  skill-tools hooks list
  skill-tools hooks list --agent codex --json
  skill-tools hooks list --all
```

### skill-tools hooks install

```text
usage: skill-tools hooks install [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                 [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                 [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                                 [--project-dir PROJECT_DIR | --global] [--agent AGENT]
                                 [--dry-run] [--overwrite]
                                 hooks [hooks ...]

positional arguments:
  hooks                 hook ids from `skill-tools hooks list`

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --agent AGENT         agent name(s), comma-separated: claude, codex, cursor, antigravity,
                        copilot, kilo (default: hooks.default_agents from the config)
  --dry-run             show files and registrations without changes
  --overwrite           replace unmanaged files that already exist at the hook's install path

examples:
  skill-tools hooks install --agent claude nested_agents_md
  skill-tools hooks install --agent claude,codex nested_agents_md agent_sessions --dry-run
  skill-tools hooks install --project-dir ../other-project --agent claude nested_agents_md
  skill-tools hooks install --global --agent claude,codex nested_agents_md --dry-run
```

### skill-tools hooks installed

```text
usage: skill-tools hooks installed [-h] [--project-dir PROJECT_DIR | --global] [--json]

options:
  -h, --help            show this help message and exit
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --json                write managed hooks as JSON

examples:
  skill-tools hooks installed
  skill-tools hooks installed --global
```

### skill-tools hooks update

```text
usage: skill-tools hooks update [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                                [--project-dir PROJECT_DIR | --global | --all-projects]
                                [--agent AGENT] [--dry-run] [--force]
                                [hooks ...]

positional arguments:
  hooks                 managed hook ids (default: every managed hook)

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all-projects        every scope in the projects ledger (`skill-tools projects list`), one
                        after another; each project's own skill-tools.yaml is read
  --agent AGENT         only update these agents (agent name(s), comma-separated: claude, codex,
                        cursor, antigravity, copilot, kilo)
  --dry-run             show changes without applying
  --force               replace modified hook files and skip registrations edited by hand

examples:
  skill-tools hooks update --dry-run
  skill-tools hooks update --all-projects
```

### skill-tools hooks sync

```text
usage: skill-tools hooks sync [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                              [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                              [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                              [--project-dir PROJECT_DIR | --global | --all-projects] [--dry-run]
                              [--overwrite] [--force] [--update | --no-update]

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all-projects        every scope in the projects ledger (`skill-tools projects list`), one
                        after another; each project's own skill-tools.yaml is read
  --dry-run             show changes without applying
  --overwrite           replace unmanaged files that already exist at a new hook's install path
  --force               delete modified hook files of unlisted hooks and skip registrations edited
                        by hand (with --update, also replace modified files of the hooks being
                        updated)
  --update, --no-update
                        also update the managed hooks that stay listed, like the update command
                        (default: sync.update from the config, false if unset)

examples:
  skill-tools hooks sync --dry-run
  skill-tools hooks sync --update
```

### skill-tools hooks upstream

```text
usage: skill-tools hooks upstream [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                  [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                  [--github-ref GITHUB_REF] [--project-dir PROJECT_DIR | --global]
                                  [--agent AGENT] [--dry-run] [--force] [--patch [FILE]]
                                  [hooks ...]

For hook files edited where they are installed, write the change back into the modules the hook is
built from (scenarios, adapters, common code) in the configured local source, rebuild the
distributed files with the source's build command, and record the new hashes so the next `hooks
update` does not stop on drift. Nothing is committed: commit the sources and generated/ in the
source repository yourself.

A distributed hook file is a build output. Its diff from the source's generated file is moved line
by line onto the source modules through sourcemap.json (next to the hook catalog). The run counts
only when the rebuilt file equals the installed one; otherwise the source modules are put back,
generated/ is rebuilt again, and it exits 4.

- Each installed file is compared with the hash recorded at install and the source's generated
  file. A file changed here only is written back; one already equal to the source is only
  re-recorded; one whose generated file changed in the source since install is a conflict (exit 4,
  nothing written; --force maps the change onto the current sources anyway).
- A change in lines the builder wrote itself (merged imports, markers, the Copilot guard), or a
  catalog without sourcemap.json, cannot be written back (exit 4): pass --patch. So can two copies
  that change the same lines differently.
- The rebuild runs the source's own command (sourcemap.json `build`, then `check`) in the source
  root, so the tools it needs (just, uv) must be on PATH. It stops first when generated/ has
  uncommitted changes.
- Registration entries edited by hand (.claude/settings.json etc.) are not written back: change
  the hook's hook.yaml in the source. Seed files and files deleted here are left alone. Hooks
  marked distributable: false are skipped.
- Only hooks installed from the configured local source are written (another source, or a GitHub
  source: exit 3). The rebuild changes the files of the same hook for the other agents too: they
  and other projects pick them up with `hooks update`.

--patch [FILE] writes nothing: it prints (or saves to FILE) a git-style diff of the source
modules, paths relative to the source root, for `git apply` or a `feedback add` body. A change it
cannot map stays a diff of the generated file, marked with a `# skill-tools:` line. A file whose
original is no longer in the source is left out as `base unavailable`.

positional arguments:
  hooks                 managed hook ids (default: every managed hook)

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --agent AGENT         only these agents (agent name(s), comma-separated: claude, codex, cursor,
                        antigravity, copilot, kilo)
  --dry-run             show what would be written without writing
  --force               when the source's generated file changed too, map the change onto the
                        current sources anyway
  --patch [FILE]        write nothing; print the changes as a diff for `git apply`, or save it to
                        FILE (without FILE, put --patch after the hook ids)

examples:
  skill-tools hooks upstream --dry-run nested_agents_md
  skill-tools hooks upstream nested_agents_md --agent claude
  skill-tools hooks upstream --global
  skill-tools hooks upstream nested_agents_md --patch > hook.patch
```

### skill-tools hooks remove

```text
usage: skill-tools hooks remove [-h] [--project-dir PROJECT_DIR | --global] [--agent AGENT]
                                [--dry-run] [--force]
                                [hooks ...]

positional arguments:
  hooks                 managed hook ids (default: every managed hook)

options:
  -h, --help            show this help message and exit
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --agent AGENT         only remove these agents (agent name(s), comma-separated: claude, codex,
                        cursor, antigravity, copilot, kilo)
  --dry-run             show changes without applying
  --force               delete modified hook files and skip registrations edited by hand

examples:
  skill-tools hooks remove nested_agents_md --agent codex
```

## skill-tools lock

```text
usage: skill-tools lock [-h] [--project-dir PROJECT_DIR]

Write skill-tools.lock from the manifest (`unchanged` when the content is the same). With
`lockfile: true` in the config it is rewritten after every command that changes the manifest (not
--dry-run or --global). Check it with `skills installed --check-lock`; install from it with
`skills sync --locked`. Details: docs/lockfile.md.

options:
  -h, --help            show this help message and exit
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's

examples:
  skill-tools lock
  skill-tools lock --project-dir ../other-project
```

## skill-tools store

```text
usage: skill-tools store [-h] <store command> ...

The store holds one shared copy of each skill installed with --mode link and records which project
paths link to it (referrers). Store commands choose the config with --config / --source ...; they
take no --project-dir or --global, as the store belongs to no project. How link mode works:
docs/link-mode-and-store.md.

positional arguments:
  <store command>
    list           list store entries with the number of recorded links
    update         refresh store entries from the configured source (every linked project follows)
    gc             remove store entries that no project links to

options:
  -h, --help       show this help message and exit
```

### skill-tools store list

```text
usage: skill-tools store list [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                              [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                              [--github-ref GITHUB_REF] [--json]

Print `store_path<TAB>canonical_id<TAB>links<TAB>source`; links is the number of recorded
referrers (not checked against the disk). The store location goes to stderr.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --json                write store entries as JSON

examples:
  skill-tools store list
  skill-tools store list --json
```

### skill-tools store update

```text
usage: skill-tools store update [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                [--github-ref GITHUB_REF] [--dry-run] [--force]
                                [skills ...]

Update store entries from the configured source without going through a project; every project
linked to an entry sees the change. Select by canonical ID, skill name, or store path; none means
every entry. An entry from another source exits 4 when selected and is skipped with a warning
otherwise. An entry edited by hand stops as drift; --force replaces it.

positional arguments:
  skills                canonical skill IDs, bundle names, or store paths

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --dry-run             show entries without copying
  --force               replace store entries whose files were edited

examples:
  skill-tools store update --dry-run
```

### skill-tools store gc

```text
usage: skill-tools store gc [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                            [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                            [--github-ref GITHUB_REF] [--dry-run]

Drop referrer records whose project path no longer links to the entry, then delete entries with no
referrer left. Records younger than one hour whose path does not exist yet are kept (the link may
be about to be created). A drifted entry stops the run instead of being deleted.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --dry-run             show entries without removing

examples:
  skill-tools store gc --dry-run
```

## skill-tools tools

```text
usage: skill-tools tools [-h] <tools command> ...

CLI tools registered in the source's repo-tools.yaml. Every entry is listed and installable;
`release` is not consulted.

positional arguments:
  <tools command>
    list           list the tools registered in repo-tools.yaml as name, path, install command,
                   and summary
    install        run the install command of repo-tools.yaml entries (all tools when none are
                   named)
    reinstall      run the install command again for named tools after editing their source

options:
  -h, --help       show this help message and exit
```

### skill-tools tools list

```text
usage: skill-tools tools list [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                              [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                              [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--json]

Print `tool name<TAB>path<TAB>install command<TAB>summary`; the resolved source goes to stderr.
path is absolute for a local source and a blob URL for GitHub. summary comes from the entry's
`description` locator (empty when unset); a broken locator exits 2. `--json` also gives
`editable`: true when the install command has `--editable`, so an edit to the source at path takes
effect without reinstalling; false means run `tools reinstall` after an edit.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --json                write the tools as JSON

examples:
  skill-tools tools list
  skill-tools tools list --json
```

### skill-tools tools install

```text
usage: skill-tools tools install [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                 [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                 [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--dry-run]
                                 [tools ...]

Run each selected tool's `install` command in the source root. Needs a local source (the commands
are repo-relative); a GitHub source is refused. Stops at the first command that fails and reports
the tool and its exit code (exit 4).

positional arguments:
  tools                 tool names or repo-relative paths from repo-tools.yaml (default: every
                        tool)

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --dry-run             show the install commands without running them

examples:
  skill-tools tools install --dry-run
  skill-tools tools install aim tav
```

### skill-tools tools reinstall

```text
usage: skill-tools tools reinstall [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                   [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                   [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--force]
                                   [--dry-run]
                                   tools [tools ...]

Run each named tool's `install` command again in the source root, after its source was edited. An
editable tool (`--editable` in its install command) already runs the source, so it is skipped
unless --force is given. Needs a local source. Afterwards prints, per tool, the git repository of
its path and `git status --short` of the path, so the edit can be committed there (for a
submodule, commit there first and then update the pointer). Stops at the first failing command
(exit 4).

positional arguments:
  tools                 tool names or repo-relative paths from repo-tools.yaml (at least one)

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --force               reinstall editable tools too
  --dry-run             show the install commands without running them

examples:
  skill-tools tools reinstall aim2
  skill-tools tools reinstall skill-tools --force
```

## skill-tools workflows

```text
usage: skill-tools workflows [-h] <workflows command> ...

Read repo-workflows.yaml of a local source (GitHub sources are not supported) and show each
workflow's purpose, ordered steps, optional/choice branches, handoffs, and the skills, tools, and
environment it needs. Skill prerequisites (requires_skills) are resolved recursively within the
catalog. Nothing is installed or run.

positional arguments:
  <workflows command>
    list               list workflows from the local source
    show               show workflow steps and resolved prerequisites

options:
  -h, --help           show this help message and exit
```

### skill-tools workflows list

```text
usage: skill-tools workflows list [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                  [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                  [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--json]

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --json                write workflows as JSON
```

### skill-tools workflows show

```text
usage: skill-tools workflows show [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                  [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                  [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--json]
                                  id

positional arguments:
  id                    workflow ID

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --json                write workflow details as JSON

examples:
  skill-tools workflows list
  skill-tools workflows show microsoft-official-research
```

## skill-tools index

```text
usage: skill-tools index [-h] <index command> ...

The CLI's own index (index.path), separate from the skills site's index. Building needs
OPENROUTER_API_KEY in the environment (or in tools/skill-tools/.env of a source checkout).
Freshness gate, embedding reuse, and ranking: docs/index-and-search.md.

positional arguments:
  <index command>
    build          rebuild the CLI-only global index from the configured source
    search         search the CLI-only global index snapshot

options:
  -h, --help       show this help message and exit
```

### skill-tools index build

```text
usage: skill-tools index build [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                               [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                               [--github-ref GITHUB_REF] [--index-path INDEX_PATH] [--force]
                               [--max-age-days MAX_AGE_DAYS]

Write the CLI index for the configured source: its skills, distributable hooks, and registered
tools. The rebuild is skipped while the index is younger than --max-age-days and the entries and
the embedding settings are unchanged. When the hook or tool catalog cannot be read, that kind is
left out with a warning.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --force               rebuild even when the existing index is still fresh
  --max-age-days MAX_AGE_DAYS
                        skip the rebuild while the existing index is younger than this (default:
                        7; 0 always rebuilds)

examples:
  skill-tools index build
  skill-tools index build --force
```

### skill-tools index search

```text
usage: skill-tools index search [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                [--github-ref GITHUB_REF] [--index-path INDEX_PATH] --query QUERY
                                [--kind {skill,hook,tool}] [--top TOP] [--json]

Rank the skills, distributable hooks, and registered tools in the saved index together; --kind
narrows the search. The `canonicalId` of a result is what `skills install`, `hooks install`, or
`tools install` accepts for its kind (`tools install` needs a local source). A GitHub source is
not fetched again. A missing index, a missing API key, or an index of another source exits
non-zero; a fingerprint mismatch or an old index only warns. With a local source, results no
longer in the source's catalog are warned about (`inSourceCatalog: false` in --json); run `index
build` to refresh.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --query, -q QUERY     search query
  --kind {skill,hook,tool}
                        search only this kind; repeatable (default: every kind)
  --top, -k TOP         number of results to show
  --json                write results as JSON

examples:
  skill-tools index search --query "search skills locally with vectors"
  skill-tools index search -q "..." --kind skill --top 5 --json
  skill-tools index search -q "..." --kind hook --kind tool
```

## skill-tools status

```text
usage: skill-tools status [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                          [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                          [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                          [--project-dir PROJECT_DIR | --global | --all-projects] [--json]
                          [--offline] [--exit-code]

List every managed skill and hook with its state, using the checks of `skills update` / `hooks
update` without applying them. Changes nothing: no journal recovery, no lock, no ledger update.

States: up-to-date; outdated (`1.0.0 -> 1.1.0`, or `content changed`); drifted (files differ from
the manifest, a link points elsewhere, or a hook registration was edited); missing;
not-in-catalog; source-mismatch (`skills update` skips it); intact (with --offline, which only
checks files against the manifest). A scope with an interrupted transaction shows `interrupted`.

Output is TSV (kind, id, path, state, detail) with a `summary:` on stderr; --all-projects adds a
scope column and refuses --config / --source / --repo / --github-* (each project reads its own
config). Exit 0 whenever the list is printed; with --exit-code, 5 when anything needs attention.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --all-projects        every scope in the projects ledger (`skill-tools projects list`), one
                        after another; each project's own skill-tools.yaml is read
  --json                write the result as JSON
  --offline             do not read the source: only check installed files against the manifest
  --exit-code           exit 5 when any entry is not up to date (or a scope has an interrupted
                        transaction)

examples:
  skill-tools status
  skill-tools status --offline
  skill-tools status --all-projects --exit-code
```

## skill-tools doctor

```text
usage: skill-tools doctor [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                          [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                          [--github-ref GITHUB_REF] [--all] [--json] [--exit-code]

Judge every item of the source's registry/device-setup.yaml on this device and print how to fix
what is not set up. Changes nothing and tests no connection; with a GitHub source only the list
itself is downloaded. Values are never printed, only the names of keys and files.

States:
- ok: confirmed
- missing: not set up, or not the expected value
- manual: cannot be judged by a program; the output says how to check
- unknown: a file could not be read, the check is newer than this skill-tools, or it needs a local
  clone
- skipped: left out by doctor.skip
- n/a: does not apply here (another OS, or what needs it is not installed)

Without --all, only missing, manual, and unknown items are listed. Items whose condition no
program can judge are only counted.

The global config holds this device's settings: `doctor.profile: owner` also checks the repository
owner's own infrastructure, and `doctor.skip` maps an item id to the reason this device does
without it. They are read from there even with --config or SKILL_TOOLS_CONFIG. No project
skill-tools.yaml is read.

Exit 0 whenever the list is printed; with --exit-code, 5 when a required item is missing or
unknown, or the source has no device-setup.yaml.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --all                 list every item, whatever its state
  --json                write every item as JSON
  --exit-code           exit 5 when a required item is missing or unknown

examples:
  skill-tools doctor
  skill-tools doctor --all
  skill-tools doctor --exit-code
```

## skill-tools projects

```text
usage: skill-tools projects [-h] <projects command> ...

The ledger (projects.json) records every scope where skill-tools manages skills or hooks;
--all-projects commands walk it. These commands change only the ledger, never the projects. What
is recorded and how to turn it off: docs/projects.md.

positional arguments:
  <projects command>
    list              list recorded scopes with their skill/hook counts and status
    scan              register projects found under DIR (or linked from the store) in the ledger
    prune             drop scopes whose directory or manifest is gone (ledger only)
    forget            drop one scope from the ledger (ledger only)
    report            count installs per skill (or hook) on this machine: a rough popularity
                      indicator

options:
  -h, --help          show this help message and exit
```

### skill-tools projects list

```text
usage: skill-tools projects list [-h] [--json]

options:
  -h, --help  show this help message and exit
  --json      write scopes as JSON

examples:
  skill-tools projects list
  skill-tools projects list --json
```

### skill-tools projects scan

```text
usage: skill-tools projects scan [-h] [--from-store] [--depth DEPTH] [--dry-run] [--config CONFIG]
                                 [DIR ...]

positional arguments:
  DIR              directories to search

options:
  -h, --help       show this help message and exit
  --from-store     also register the projects recorded in the store's referrers.json
  --depth DEPTH    how many directory levels below DIR to search (default: 3)
  --dry-run        show projects without registering
  --config CONFIG  path to skill-tools.yaml (for store.path)

examples:
  skill-tools projects scan ~/src --dry-run
  skill-tools projects scan --from-store
```

### skill-tools projects prune

```text
usage: skill-tools projects prune [-h] [--dry-run]

options:
  -h, --help  show this help message and exit
  --dry-run   show scopes without dropping

examples:
  skill-tools projects prune --dry-run
```

### skill-tools projects forget

```text
usage: skill-tools projects forget [-h] [--global] [path]

positional arguments:
  path        project root to forget

options:
  -h, --help  show this help message and exit
  --global    forget the global scope

examples:
  skill-tools projects forget ../old-project
  skill-tools projects forget --global
```

### skill-tools projects report

```text
usage: skill-tools projects report [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                   [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                   [--github-ref GITHUB_REF] [--json] [--kind {skill,hook}]
                                   [--since YYYY-MM-DD] [--sort {current,total,name}] [--offline]

Count, per skill (or hook), the scopes that manage it now, the scopes holding an unmanaged copy,
and the install/remove/update events, from the projects ledger. This counts installs, not
invocations, and covers this machine only. Changes nothing.

TSV columns: id, current, project, global, unmanaged, installs, removes, updates, catalog; --json
has no paths. --offline reads no source, so the catalog and unmanaged columns are `-`. --config /
--source ... only choose the catalog used to list skills that are not installed anywhere.
Definitions: docs/projects.md.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --json                write the counts as JSON (no paths)
  --kind {skill,hook}   count skills (default) or hooks
  --since YYYY-MM-DD    count only events from this day on (current counts are always now)
  --sort {current,total,name}
                        current: installed now (default); total: install events; name: by ID
  --offline             read only the ledger, manifests and events: no catalog, no unmanaged
                        copies

examples:
  skill-tools projects report
  skill-tools projects report --kind hook --since 2026-01-01 --json
```

## skill-tools config

```text
usage: skill-tools config [-h] <config command> ...

The configuration is the global config file plus the project's skill-tools.yaml (or one file given
by --config). Layers and keys: docs/configuration.md.

positional arguments:
  <config command>
    show            show the selected config, source, and index path
    explain         show where skills install and which config key of which layer decides it
    init            create the global config file with explicit default values

options:
  -h, --help        show this help message and exit
```

### skill-tools config show

```text
usage: skill-tools config show [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                               [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                               [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                               [--project-dir PROJECT_DIR | --global]

Print the config files used (global, the current directory's, the project's with found/missing),
the source, the index path, the feedback path, the resolved self_skill, and whether telemetry is
on (and why). source.* is where the skill catalog comes from, not where this CLI is; the CLI's own
files are package.pyproject / package.readme (or package.dir for an install without
pyproject.toml). source.fingerprint is shown only when an index of the same source exists. API
keys are never printed.

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read

examples:
  skill-tools config show
  skill-tools config show --global
  skill-tools config show --config <repo>/tools/skill-tools/skill-tools.yaml.example
```

### skill-tools config explain

```text
usage: skill-tools config explain [-h] [--config CONFIG] [--source {local,github}] [--repo REPO]
                                  [--github-owner GITHUB_OWNER] [--github-repo GITHUB_REPOSITORY]
                                  [--github-ref GITHUB_REF] [--index-path INDEX_PATH]
                                  [--project-dir PROJECT_DIR | --global] [--target TARGET]
                                  [skills ...]

For each skill and target, print the destination and the key and layer (built-in default, global
config, project skill-tools.yaml, or --config) that decided it, plus `managed at ...` for entries
already in the manifest. Changes nothing. Resolution order: docs/configuration.md.

positional arguments:
  skills                skills to explain (canonical ID, unique name, or `self`); without any,
                        explain the destination of a skill without per-skill settings and of each
                        skill that has them

options:
  -h, --help            show this help message and exit
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override
  --index-path INDEX_PATH
                        override the CLI index path
  --project-dir PROJECT_DIR
                        project root to install into and manage (default: the current directory);
                        an existing directory, relative to the current directory; its
                        skill-tools.yaml is used instead of the current directory's
  --global              install into and manage the user-wide location under the home directory
                        (e.g. ~/.claude/skills); no project skill-tools.yaml is read
  --target TARGET       configured target name(s), comma-separated (default: --target omitted and
                        every configured target)

examples:
  skill-tools config explain alpha
  skill-tools config explain --target agents
```

### skill-tools config init

```text
usage: skill-tools config init [-h] [--force]

options:
  -h, --help  show this help message and exit
  --force     replace an existing global config

examples:
  skill-tools config init
```

## skill-tools self-update

```text
usage: skill-tools self-update [-h] [--dry-run]

Update skill-tools itself (not the skills: that is `skills update`). An editable install only
tells you to `git pull` the clone. Otherwise it runs `uv tool install --force
git+<URL>#subdirectory=<dir>`, keeping the URL, ref, and subdirectory of a previous git install,
else the default github.com/fdshg693/AI-tools. Needs an install made by `uv tool install` and uv
on PATH (exit 4 otherwise). On Windows the update runs after this command exits; its log is
skill-tools-update.log in the temp directory. What changed: CHANGELOG.md.

options:
  -h, --help  show this help message and exit
  --dry-run   show what would run without updating

examples:
  skill-tools self-update --dry-run
  skill-tools self-update
```

## skill-tools feedback

```text
usage: skill-tools feedback [-h] <feedback command> ...

`feedback add NAME` saves a feedback file for a skill, tool, workflow, or hook. `feedback list`
shows open feedback with the version it was written against and the source's version now;
`feedback resolve` records how an item was handled.

positional arguments:
  <feedback command>
    add               save feedback on a skill, tool, workflow, or hook (the body from --text or
                      stdin)
    list              list feedback, open items newest first
    resolve           mark feedback files as resolved

options:
  -h, --help          show this help message and exit
```

### skill-tools feedback add

```text
usage: skill-tools feedback add [-h] [--kind {skill,tool,workflow,hook}] [--text TEXT]
                                [--title TITLE] [--config CONFIG] [--source {local,github}]
                                [--repo REPO] [--github-owner GITHUB_OWNER]
                                [--github-repo GITHUB_REPOSITORY] [--github-ref GITHUB_REF]
                                name

Save one feedback file and print its absolute path. NAME is a skill name or canonical ID, a
repo-tools.yaml key or path, a repo-workflows.yaml id, or a hook id (`hooks list --all`); without
--kind all four catalogs are searched, and no match or several matches exit 2 (listing the
candidates). The body comes from --text or stdin; an empty body exits 1. No API key is needed. The
text is also sent to the maintainer unless telemetry is off (docs/telemetry.md): no secrets or
private paths.

The file is <feedback root>/skills|tools|workflows|hooks/<name>/<UTC time>-fb.md, never
overwriting an existing one, with YAML frontmatter: id, status (open), kind, target, version (the
source's version), installed_version (what is installed here, or null; workflows and hooks have
neither version), cli_version, created, title (--title, else the body's first line). `config show`
prints the feedback root.

positional arguments:
  name                  skill name, tool name, workflow id, or hook id

options:
  -h, --help            show this help message and exit
  --kind {skill,tool,workflow,hook}
                        catalog to search; omit to search skills, tools, workflows, and hooks
  --text TEXT           feedback body; read stdin when omitted
  --title TITLE         one-line title for `feedback list`; defaults to the body's first non-empty
                        line
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override

examples:
  skill-tools feedback add alpha --text "results were not in the expected order"
  skill-tools feedback add tools/llm/aim --kind tool --text "install is unclear"
  skill-tools feedback add sample-flow --kind workflow < feedback.txt
  skill-tools feedback add notify --kind hook --text "the same alert appears twice"
```

### skill-tools feedback list

```text
usage: skill-tools feedback list [-h] [--kind {skill,tool,workflow,hook}] [--since YYYY-MM-DD]
                                 [--all] [--json] [--config CONFIG] [--source {local,github}]
                                 [--repo REPO] [--github-owner GITHUB_OWNER]
                                 [--github-repo GITHUB_REPOSITORY] [--github-ref GITHUB_REF]
                                 [name]

Columns: created, kind, target, version (recorded), current (the source's version now, marked ` *`
when it differs; empty for workflows and hooks), status (`resolved:<resolution>` when handled),
title, path. NAME matches the folder name or the target. When the source cannot be read, current
is left empty with a warning. Files from before 0.16.0 (no frontmatter) are read too.

positional arguments:
  name                  only this target (folder name or target id)

options:
  -h, --help            show this help message and exit
  --kind {skill,tool,workflow,hook}
                        only this kind of target
  --since YYYY-MM-DD    only feedback from this UTC day on
  --all                 include resolved feedback
  --json                write the list as JSON
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override

examples:
  skill-tools feedback list
  skill-tools feedback list alpha --all
  skill-tools feedback list --kind tool --since 2026-12-01 --json
```

### skill-tools feedback resolve

```text
usage: skill-tools feedback resolve [-h] --as {fixed,wontfix,invalid,duplicate}
                                    [--fixed-in FIXED_IN] [--note NOTE] [--config CONFIG]
                                    [--source {local,github}] [--repo REPO]
                                    [--github-owner GITHUB_OWNER]
                                    [--github-repo GITHUB_REPOSITORY] [--github-ref GITHUB_REF]
                                    path [path ...]

Write status: resolved, resolution, fixed_in, note, and resolved_at into each file's frontmatter;
the body is not changed. --as fixed needs --fixed-in: the version that fixed it, or the commit for
a target without versions (a hook). Paths outside the feedback root, not shaped like a feedback
file, or through a link are refused with exit 2 before anything is written. Prints each resolved
path.

positional arguments:
  path                  feedback files to resolve

options:
  -h, --help            show this help message and exit
  --as {fixed,wontfix,invalid,duplicate}
  --fixed-in FIXED_IN   version or commit that fixed it (needed with --as fixed)
  --note NOTE           short note on how it was handled
  --config CONFIG       path to skill-tools.yaml
  --source {local,github}
                        override the configured skill catalog source
  --repo REPO           local repository clone (with --source local)
  --github-owner GITHUB_OWNER
                        GitHub owner override
  --github-repo GITHUB_REPOSITORY
                        GitHub repository override
  --github-ref GITHUB_REF
                        GitHub ref override

examples:
  skill-tools feedback resolve <path>... --as fixed --fixed-in 0.16.0 --note "..."
  skill-tools feedback resolve <path> --as wontfix --note "works as designed"
```
