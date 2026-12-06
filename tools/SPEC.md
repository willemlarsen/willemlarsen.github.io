# Spec: post-file generator (slice 1)

## Post file contract (posts/<name>.txt, UTF-8)
- **Header:** lines of the form `key: value`, up to the first blank line. Keys are lower-case, and values are trimmed.
  - Required: `title`, `date` (YYYY-MM-DD), `image` (a file name in notes/img), `alt` (non-empty).
  - Optional: `slug` (matching `^[a-z0-9][a-z0-9-]{0,60}$`). It defaults to the title in lower case, with runs of non-alphanumerics turned into `-` and trimmed to 60 characters at a hyphen.
  - Unknown keys are an error, to catch typos.
- **Body:** everything after the blank line.
  - Blocks are separated by one or more blank lines, and each block is one paragraph.
  - Single line breaks inside a block become `<br>`.
  - Text is escaped with Python's `html.escape(s, quote=True)`, matching the existing pages (`&#x27;`, `&quot;`).
  - The body must have at least one paragraph.

## Output
- **The note page, notes/<slug>.html,** follows the existing notes' markup line for line (fixture: notes/watersheds.html):
  - `<title>{title} · Willem Larsen</title>` and `<meta name="description" content="{first paragraph}">`
  - the same font links, stylesheet, nav, `<h1>` and `<p class="date">` written as "Month D, YYYY"
  - `<img class="art" src="img/{image}" alt="{alt}" width=W height=H>`, with W and H read from the JPEG or PNG header
  - one `<p>` per paragraph
  - the closing `<p class="about">Field notes from my work at <a href="https://clickchain.ai">ClickChain AI</a>. I write the notes by hand; the images are made with AI.</p>`
  - the existing footer banner
- **The index entry,** an `<li>` in the existing format (fixture: notes/index.html). Its summary is the first paragraph, cut to at most 140 characters at a word boundary, plus "…" when cut. It is inserted in date order, newest first; ties go above older entries. An existing `<li>` whose link is `{slug}.html` is replaced in place.

## Behaviour
- **Validate first, then write.** All post files are parsed and checked before any file is written. Any error writes nothing and exits non-zero with `posts/<name>.txt: <problem>`.
- **Collision check.** A slug matching a hand-built note that doesn't come from a post file is refused. Generated pages carry `<meta name="generator" content="publishing-desk">` so the generator can tell them apart.
- **Idempotent.** A second run makes byte-identical output, and files are rewritten only when their content changes.
- **Command:** `python3 tools/publish.py`, run in the blog repo root. It processes every file in posts/.

## Design (domain model; architect's condition)
- **Domain:** `Post`, a frozen dataclass value (title, date, slug, image, alt, paragraphs), built only by `parse_post(data, name) (data is the file's bytes; it decodes strict UTF-8 itself — Amaya, build cycle 5)`, which raises `PostError`.
- **Domain services:** `render_note(post, image_size) -> str` and `upsert_index(index_html, post) -> str`. Both are pure string functions.
- **Infrastructure:** `image_size(path)` reads the JPEG or PNG header. `main()` reads posts/, validates everything, then writes only the changed files.
- **Files:** one module, tools/publish.py (standard library only), and tests in tools/test_publish.py, run with `python3 -m unittest`.

## Accessibility
- Alt text is required. The page keeps the existing template's `lang="en"`, headings and nav.
- A WCAG 2.1 AA check of the template runs once at review (axe in the browser). Content can't change the template's structure.

---
# Revision 2: answers to define jury gov-f33f22828173 (12 blocking items)

## A. Parsing and normalization
- The file is decoded as strict UTF-8 (an invalid byte is an error). A leading BOM is removed. CRLF and CR become LF.
- **Header lines** must match `^([a-z]+):[ \t]*(.*)$`, and the value is trimmed. These are errors:
  - any other non-blank line before the first blank line (a malformed header line)
  - a duplicate key, or an unknown key
  - an empty required value
- **Title and alt:** internal runs of whitespace are collapsed to one space.
- **Date:** must be `YYYY-MM-DD` and a real calendar date (`date.fromisoformat`). Otherwise it's an error.
- **Body blocks:**
  - A line that is empty or whitespace-only is blank.
  - Blocks are separated by one or more blank lines.
  - Inside a block, each line is right-trimmed and the block is trimmed.
  - At least one block is required.
- **Body text is plain text:**
  - The only markup produced is `<br>` for a line break inside a block.
  - `#`, `*`, colons and URLs are literal text.
  - Unicode is kept as is.

## B. Escaping, per context
- Every dynamic value is escaped with `html.escape(value, quote=True)`. That covers the `<title>` text, the meta description content attribute, the `<h1>`, the `<p>` text, the `alt` attribute, and the index's strong text and summary span.
- The summary is cut on the raw text first, then escaped.
- **URL and path values** (the page href `{slug}.html` and `img/{image}`) come only from the constrained character sets below, so they need no escaping. They're still passed through `html.escape` as a guard.
- Fixture tests check one string per context containing `<>&"'`.

## C. Image and path rules
- `image` must match `^[A-Za-z0-9][A-Za-z0-9._-]*\.(jpg|jpeg|png)$`, case-insensitive. That rules out separators, `..` and absolute paths.
- `realpath(notes/img/<image>)` must sit inside `realpath(notes/img)`, which stops a symlink from escaping. It must also be a regular file.
- Width and height are read from the JPEG SOF or PNG IHDR header and must be positive whole numbers. These are errors that name the file:
  - an unreadable file
  - a truncated or malformed header
  - an extension that doesn't match the format

## D. Slugs and page ownership
- `slug` must match `^[a-z0-9][a-z0-9-]{0,60}$`. A default slug that comes out empty is an error.
- If two posts resolve to the same slug, it's an error naming both files.
- **Ownership marker:** a generated page's `<head>` contains exactly one line, `<meta name="generator" content="publishing-desk">`.
- The generator writes `notes/<slug>.html` only when the file doesn't exist, or when it exists and contains exactly one marker line. These cases are errors:
  - an existing page with no marker: "collides with hand-built note"
  - an existing page with two or more markers
- **Orphans:** a page that carries the marker but has no post file with that slug (for example, the title changed and the slug changed with it) is an error. The message is "orphaned generated page notes/x.html: restore its post's slug or delete the page". Nothing is deleted automatically.

## E. Index ownership and placement
- **Managed region:** the lines strictly between the single line `  <ul class="notes">` and the next line `  </ul>`. If there isn't exactly one such region, it's an error.
- **Generated entry identity:** an `<li data-generated="publishing-desk" data-slug="{slug}">`, on one line. Hand-built `<li>` lines are never rewritten, reformatted or moved.
- **Upsert:**
  - A line marked with the post's slug is replaced in place when its date hasn't changed.
  - If the date has changed, the line is removed and reinserted by date.
  - Two or more lines marked with the same slug is an error.
  - A marked line whose slug has no post is an orphan error, as in D.
- **Ordering:**
  - An entry is inserted above the first `<li>` line whose date, parsed from its `<span>` as "Month D, YYYY ·", is earlier than the post's date. If there's no such line, it goes at the end of the region.
  - On an equal date, a generated entry goes above existing entries.
  - Among several posts with the same date, the order is slug ascending.
  - A `<li>` line whose date can't be parsed is an error.
- **Byte preservation:** only inserted, replaced or removed lines change. Line endings stay LF, and no other whitespace changes.

## F. Batch and failure contract (observable at the command boundary)
- **Phase 1, plan (no writes):**
  1. Check that posts/, notes/, notes/img/ and notes/index.html exist.
  2. Parse every posts/*.txt.
  3. Inspect the images.
  4. Check ownership and orphans.
  5. Parse the index.
  6. Render every page and the new index in memory.
  Any error in any of these steps, in any file, counts as a validation failure.
- **On validation failure:**
  - Every error is printed to **stderr**, one per line, sorted, in the form `<repo-relative path>: <problem>`.
  - Exit code is **1**. **No byte of any file changes.**
- **Phase 2, write:**
  - Only changed files are written: each goes to a temp file in the same directory, then `os.replace`. Pages are written first, the index last.
  - stdout lists `wrote <path>` for each changed file, or `no changes`. Exit code is **0**.
  - A write failure in phase 2 prints `<path>: write failed: <reason>` to stderr and exits **2**.
  - **Recovery guarantee:** the output is fully determined by posts/ and the hand-built files. So rerunning after fixing the cause, or `git checkout -- notes/`, restores consistency. The blog is a git repo, and no push happens in slice 1.
- **Concurrency:** a lock file `posts/.publish.lock` is created with O_EXCL. If it already exists, the run fails with `posts/.publish.lock: another run is in progress` and exit 1. The lock is removed in a `finally` block.

## G. Acceptance gate scope
- **Accessibility, slice 1 acceptance:**
  - axe-core run in Chrome on the generated page and on watersheds.html, desktop and 390px width, with rule tags wcag2a, wcag2aa, wcag21a and wcag21aa. Required result: **zero violations** on the generated page.
  - Manual checks: `lang="en"`; a unique `<title>`; exactly one `<h1>`; the nav links reachable and visibly focused by keyboard; alt text present (meaningfulness confirmed by Willem).
  - Evidence goes to evidence/a11y.md.
- **The 3-post polish test is not a slice 1 acceptance condition.** It's recorded as the gate for slice 3 (Willem, 2026-12-05).

---
# Revision 3: answers to define jury gov-1da5cf2e8184 (2 blocking items; architect, sentinel and test-architect approved)

## F2. Write-phase contract: partial commit, chosen over batch atomicity
- **What a write failure leaves on disk:**
  - Phase 2 writes the changed pages one by one in slug order, then the index last. Each file is replaced atomically through a temp file and `os.replace`, so no single file is ever half-written.
  - If a write fails, every file written before it has its new content. The failing file and every file after it keep their old content. The index is either fully old (any failure before the index write) or fully new.
  - A page can therefore exist before its index entry does. Temp files from the failing write are removed.
- **What it reports:**
  - stdout has `wrote <path>` for each file written before the failure.
  - stderr has `<path>: write failed: <OS reason>` for the failing file, then `run again after fixing the cause; no files were removed`.
  - Exit code is **2**.
- **Recovery is safe:**
  - Rerunning after fixing the cause is the recovery procedure. A rerun validates from scratch.
  - A page already written in the failed run carries the marker and still has its post, so it isn't a collision or an orphan. Its missing index entry is simply inserted.
  - Unchanged files aren't rewritten, so the rerun completes exactly the outstanding writes. A rerun is always safe and is idempotent.
  - Alternative: `git checkout -- notes/` restores the last committed state.
- **Acceptance:** an integration test injects a failure on the second write (a monkeypatched `os.replace`) and asserts all of the following: the first file is new; the second file and the index are old; the exact stdout and stderr; exit 2; and a clean rerun leaves the tree identical to one uninterrupted run.

## F3. Diagnostics for missing or inaccessible inputs
- For posts/, notes/ and notes/img/ (directories) and notes/index.html (a file), exactly one message per path, in priority order:

  | Condition | Message |
  |---|---|
  | missing | `<path>: missing` |
  | wrong kind | `<path>: not a directory` or `<path>: not a file` |
  | can't be read | `<path>: not readable (permission denied)` |
  | notes/ or notes/index.html can't be written | `<path>: not writable (permission denied)` |

- Each post file that can't be read gets `posts/<name>.txt: not readable (permission denied)`.
- These join the other Phase 1 errors: all are reported, sorted, on stderr, with exit **1** and **no byte changed**.
- If posts/ or notes/ is missing, checks that depend on it are skipped, so no follow-on errors pile up.
- **Acceptance:** an integration test per row (missing, wrong kind, a chmod 000 directory, a read-only index) asserts the exact message, exit 1, and an unchanged tree.

## Follow-ups recorded (not blocking)
- critic#i2 (rejected 3–1): the evidence of the problem is recorded in the discovery folder (../disc-20261205-write-once-publish: git history of notes/, the LinkedIn activity count, Willem's walk-through). The fixtures are notes/watersheds.html and notes/index.html at commit 8071f13.
- This tool is offline local tooling. Deployment, telemetry and health obligations (ENG-5.x, ENG-7.x) belong to slice 2, which publishes to the live site.
