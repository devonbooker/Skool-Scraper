# CLI examples

All commands are subcommands of `archive` and accept `--config PATH`.

## login

```bash
archive login              # log in if needed, reuse an existing session
archive login --force      # force a fresh login (e.g. after a password change)
```

Persists cookies/localStorage to `storage_state_path` so future runs skip the
login form.

## sync

```bash
archive sync                       # archive everything you can access
archive sync --community growth    # restrict to one community slug
```

Incremental by design: unchanged lessons are detected by content hash and
skipped; only new/updated lessons are written and only their (new) attachments
are downloaded. A summary table prints at the end:

```
              Sync summary
 Communities              3
 Classrooms              11
 Modules                 47
 New lessons             12
 Updated lessons          3
 Unchanged lessons      488
 Attachments downloaded   9
 Errors                   0
```

## search

```bash
archive search "marketing"                     # keyword search
archive search "funnels" --community growth     # filter by community
archive search "sales" --module "Cold Outreach" # filter by module
archive search "marketng" --fuzzy               # typo-tolerant fuzzy match
archive search "email" --limit 50               # more results
```

Results print as a ranked table plus short snippets for the top hits.

## stats

```bash
archive stats
```

Shows counts of communities/classrooms/modules/lessons/media/attachments and a
summary of the most recent sync run.

## export

```bash
archive export markdown --out data/export   # one .md per lesson in a folder tree
archive export json --out data/export       # single archive.json
archive export html --out data/export       # single browsable archive.html
```

## verify

```bash
archive verify
```

Recomputes SHA-256 for every downloaded attachment and reports any missing or
corrupt files. Exits non-zero if problems are found (handy in scripts).

## Typical workflow

```bash
archive login
archive sync
archive verify
archive export html --out data/export
# ...later, to pick up new lessons:
archive sync
```
