# Handoff contract

A handoff is submitted UTF-8 Markdown with a stable key inside one configured
store. Keys identify documents, not chat sessions or globally unique records.
A particular source is pinned by store identity, key, revision, and content
SHA-256. A receipt proves storage of those bytes; it does not prove authorship,
completeness of a conversation, user agreement, or execution authorization.

## Save and retrieve

`save_handoff(key, title, markdown, project, expected_revision)` creates a
key when expected_revision is zero. A changed document requires the current
revision. Success durably publishes a new immutable revision and returns its
receipt. An identical retry against the latest title, project, and body returns
that receipt without another revision, even when expected_revision is older.
A retry whose content has since been replaced conflicts rather than reverting
newer work. No comparison is based on semantic similarity.

`read_handoff(key, revision)` returns the complete body plus receipt. Zero
selects the latest committed revision; a positive revision pins history. The
reader verifies the content digest before returning it. Original UTF-8 bytes,
line endings, and trailing newlines are preserved. Markdown is not parsed or
executed. Other text may be representable as Markdown content, but no media-type
negotiation, binary upload, or HTML publishing contract is implied.

Keys are 1-80 lowercase ASCII letters, digits, underscores or hyphens, starting
with a letter or digit. Titles are nonblank, up to 300 characters; project
labels are at most 100 characters. Bodies are nonblank and at most 256 KiB.

## Discovery and context budgets

`list_handoffs(project, query, offset, limit, since)` returns `schema_version: 1`,
compact summaries, the total matched count, and a nullable next_offset. A
summary carries key, revision, title, project and saved_at. Bodies and hashes
are omitted. Defaults: empty filters, offset zero, limit 20; limits 1-100 are
accepted. Results are newest first, using saved_at and then key, both descending.
The optional since value is an inclusive ISO 8601 timestamp with a timezone.

An unfiltered or project/time-filtered listing reads metadata only. A nonempty
query matches titles first, then reads a body's exact recorded revision if
needed. Disk scanning is proportional to the store, even though returned
context is bounded. Search indexing is not part of this contract.

A document whose metadata fails validation, or whose body a query cannot read
and verify, is left out of the listing; the rest of the store is still listed.
Reading that document reports the failure.

Each page is a live view. New revisions between offset requests may change
membership or ordering; pagination does not promise a frozen snapshot. Start
with one page, narrow the selection, and fetch more only when the task needs
it. Use read to retrieve selected documents rather than loading a whole store.
The CLI renders compact rows by default and exposes the same envelope with
`list --json`; display truncation does not alter stored titles.

## Storage and authority

Revisions use key/NNNNNNNN/{handoff.md,metadata.json}. Metadata retains key,
revision, title, project, UTC saved_at and SHA-256. The existing revision format
is accepted without migration. JSON field order and formatting are not identity.
Directory names and metadata identity must agree.

A store-wide lock serializes saves. Files are flushed before the pending
revision directory is renamed into place. Pending directories are not visible
as revisions. Readers use immutable committed revisions; listing validates
metadata identity, whereas body integrity is established by read. No pointer
file is a second authority for latest revision.

The store is private to its operating-system user; same-user local processes
are trusted. There is no multi-tenant authorization layer. The stdio caller or
configured authenticated tunnel defines access. The relay has no tool for
arbitrary filesystem paths, shell commands, deleting history or publishing
content. Logs and service configuration must not contain API-key values.

## Arc and Iterum boundaries

Arc imports should pin a particular relay revision and digest. Do not invent
an Arc recording/session coordinate from a relay key. Import is an explicit
adapter operation with its own receipt; revising the relay document must not
silently rewrite an accepted Arc plan.

Iterum's capture relay is a distinct product surface. It may reuse these
transport/revision mechanics, but archival evidence, analyser observations and
human curation have their own model. A handoff summary is an authored source in
its own right, not a lossless conversation export.
