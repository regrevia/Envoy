# Cangjie adapter

Status: implemented (`envoy evidence cangjie`), behind the `cangjie_adapter` flag.

Cangjie's five-agent distillation is not shipped here and is not planned. What is
shipped is the boring half that makes any distillation safe: a converter that turns
a verified Evidence Pack into a material document, preserving the original text and
the original places, and labelling anything a model produced.

```bash
envoy extensions enable cangjie_adapter
envoy evidence cangjie --pack ./pack --out ./material.json
```

JSON output is `envoy.cangjie-material/1` (see
[docs/schemas/cangjie-material-v1.schema.json](../schemas/cangjie-material-v1.schema.json)):
segments in reading order, each carrying `text`, `locator`, `locator_kind`,
`evidence_id`, `sha256`, `section_id`, and `origin`.

## Updating an existing source

```bash
envoy evidence cangjie --pack ./current --previous-pack ./previous --out ./update.md
envoy evidence cangjie --pack ./current --previous-pack ./previous --out ./material.json
```

Both packs must verify. Use the same source URL. Local files use their type
and filename because each revision has a different content hash. Select the
correct baseline when unrelated local files share a name.

Markdown can go straight to Cangjie's Markdown reader. With a baseline it
contains only new and modified passages plus review notes. Without one it
contains all segments. JSON always retains the full current material. Its
optional `changes` object maps old evidence IDs to new ones by matching
content and position, then identical content at a new location, then edits
at a shared location. Duplicate matches consume one occurrence each. Equal
truncated prefixes require review. A simultaneous edit and move may appear
as missing plus added. Missing evidence only describes these exports.

The CLI lists directly affected local knowledge units under `affected_unit_ids`.
It never rewrites units, promotes claims, or infers semantic equivalence.

## The four rules the converter enforces

1. **A verbatim segment stays verbatim.** The text is read from the pack's own
   evidence file; nothing is rewritten, re-wrapped, or trimmed except the one
   newline the pack adds for diff readability. `sha256` is the file digest, so a
   later check can prove the two agree.
2. **The place survives.** Locators are copied unchanged: page numbers stay page
   numbers, `start_seconds` stays seconds, an image region stays a region. A
   converter that flattens them into a character offset destroys the citation.
3. **Inferred text says so.** `origin` is `inferred` when the transcript came from
   ASR (`metadata.transcript_source == "asr"`) or the visual text came from OCR
   (`metadata.ocr_applied`); otherwise `source`. Original subtitles are `source`.
   The label is derived from the pack's recorded provenance, never guessed from
   the locator type — a video with real captions and a video with ASR have the same
   locator kind.
4. **No distillation, no model call.** `adapter.distilled` is always `false` and
   `adapter.note` says so. Choosing the claims worth keeping is the caller's step
   and the only one that should cost model calls.

## Failure is contained

The converter starts with `evidence_pack.verify_pack()`. A pack whose files no
longer match its manifest is refused (`pack_invalid`) before anything is written,
so a damaged pack cannot be laundered into another tool. Writing is atomic
(temp file + `os.replace`), so a failed conversion leaves no half-written
material. In the other direction, conversion only ever *reads* the pack: a test
asserts every file is byte-identical afterwards. Deleting the converted material
has no effect on the pack, and deleting the pack has no effect on the material a
read returned.

## Interface for other integrations

`cangjie_adapter.py` is one example of a two-function contract any integration can
implement:

- `convert(pack_dir) -> dict` — pure; raises `AdapterError` with a `code`.
- `write(result, out_path) -> Path` — atomic.

An adapter that needs network access or a model is out of scope for this layer:
that belongs to whatever distillation pipeline the user installs, running outside
Envoy's core, with its own credentials. Envoy's job is to make the evidence
portable and to keep the exit honest.

See also: [Evidence Pack v2](evidence-pack-v2.md) (current exports),
[Evidence Pack v1](evidence-pack-v1.md) (packs already on disk),
[Knowledge Units v1](knowledge-units-v1.md).
