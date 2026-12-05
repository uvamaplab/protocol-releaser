# protocol-releaser
A GitHub action to prepare and release a protocol for Digital Trails.

## Releasing

Protocols run this action as `uses: uvamaplab/protocol-releaser@latest`. The `latest` tag follows
the release that the Releases page marks as latest: publishing a release moves it forward, and
marking an older release as latest moves it back, both by the "Point latest at the latest release"
workflow. Commits to `main` move nothing until a release is published from them: tag the commit
(`v1.9.1` and so on) and publish a GitHub release for the tag.

GitHub runs a release event's workflow as of that release's commit, so the tag follows releases
from the first one that carries the workflow; to point `latest` at an older release, run the
workflow from the Actions tab.

## bundle.json

Every release also carries `bundle.json`, written by `bundle.py`, so the trails cloud
(azure-iac's `ProtocolReleasesSync`) reads one small file per release, instead of the repo or the
zip, for what the server needs from a protocol, such as its `agent` section. Releases made with
v1.10.x named it `bundledprotocol.json`, which the trails cloud still reads.

```json
{
  "files": { "protocol.json": "...", "protocols/control/surveys.json": "..." },
  "variables": ["global:group"],
  "resolved": { "control": "...", "treatment": "..." }
}
```

`files` holds `protocol.json` and every file its `{"type": "ref", "path": ...}` objects name,
followed recursively, as path to text. Paths with a scheme (`flow://...`) are not files and are
skipped. A path with a variable (`protocols/${global:group}/surveys.json`) includes every file the
pattern can name, and the files found are also where the variable's values come from: `control` and
`treatment` here, plus any default written as `${global:group, control}`. Nothing is declared.

`resolved` holds `protocol.json` with every reference replaced by the file it names, once per
combination of the values found, keyed by the values joined with `|` in the order of `variables`,
lower-cased (the action lower-cases file names, and the server lower-cases a participant's values
the same way). A value of `""` means the variable is not set, which resolves only where the path
has a default. A combination whose paths name no file is left out. A reader picks the entry for a
participant's values and never resolves a reference itself; the app resolves the same way on the
device today.

A `protocol.json` that is not valid JSON, or a literal reference to a file the protocol does not
have, fails the release here, where the publisher sees it; a variable pattern matching no file is a
warning.

## The variable language

Placeholders are `${namespace:name,default}`, the same in the app (digital-trails, `CLAUDE.md`
"Protocol variables"), on the server (azure-iac, `ParticipantProtocols`) and here. The namespaces
are `global` (a participant's study variable), `role` (`${role:type}` is their one type role),
`group` (`${group:prefix}` is the value of their group role under that prefix), `historical` (a
historical variable, in flows) and `code`. `${code:env}` is the study's environment: the enrolled
code document's `env` (`prod`, `test`), which the app trims and lower-cases; `${code:env,prod}`
reads `prod` while it is unset. `env` is the only name `code` has: `${code}` and `${code:study}`
are unknown. Once azure-iac #416 is deployed, the server resolves `${code:env}` from the
participant's code document, though in a `$ref` path it misses some spellings the app accepts
(`${ code : env }`, `${code://env}`), so write `${code:env}` there. Until then the server reads it
as unset. While it is unset, the server picks the `resolved` entry where `code:env` is `""`, which
exists only where the path has a default (`${code:env,prod}`); without one it finds no entry and
resolves no protocol.

Everything after the first comma is the default; whitespace inside the braces is ignored; names
match case aside. `lint.py` checks every `.json` under `src`, flows included, and fails the
release on a placeholder in any other namespace (the retired `variant:` among them), on a name
`code` does not have, or on one nested in another, since the app would leave each as written. A
placeholder that never closes is a warning. The action runs `lint.py` as its own step, once file
names are lower-cased and before any media is processed, so a protocol that fails it fails in
seconds; `bundle.py` then checks only what building `bundle.json` needs, above.

`${role}` and `${role:prefix}` are the older forms of `${role:type}` and `${group:prefix}`. They
still resolve, so each is a warning naming the new form, to write once `manifest.json`'s
`min_app_version` is an app that reads it and, in a `$ref` path, once the server does too.
`role:type` always means the type role, never a group role under the prefix `type`. `${group}`
names no group and fails the release, as `${global}` does. A `$ref` path names these variables as
written: `${role:type}` and `${group:site}` put `role:type` and `group:site` in `variables`. Once
azure-iac #417 is deployed, the server maps them to the participant's roles; until then it reads
`role:type` as their group role under the prefix `type`, and `group:site` as unset.

A placeholder only reads a value. A flow element names its output bare, in `variable_name` (or
`VariableName`, or `variable`): `global:x`, `historical:x`, `role:`, `linking:` or a name local to
the flow, which has no colon. The app saves an output under the namespace before its first colon,
matched case aside, and keeps any other name as a flow-local value it never saves. So an element's
output name fails the release when it holds a placeholder (the app reads `${global:x}` as namespace
`${global`) or when its text before the first colon is not one of those four namespaces
(`golbal:mood`, `code:env`). Conditions read variables in either form, except the env, which a
condition reads only as `${code:env}`: a bare `code:env` is plain text there. A `historictext`
element's `variable_name` names the history it shows, so the lint does not check it as an output
name.

In a condition, protocols are moving from the bare name to `${...}`, the notation for reading a
value: `["${global:x}", "=", "a"]` rather than `["global:x", "=", "a"]`. App 3.5.0 reads no
`${...}` and no role in a condition: an operand names a global or historical variable there only
when it starts with `global:` or `historical:`, in lower case and with no leading space. So a
protocol switches once `manifest.json`'s `min_app_version` reaches the first app release that
reads `${...}` in conditions, and until then a bare name is a warning, not a failure. `lint.py`
warns on an operand naming a variable bare, matched case aside: `global:x`, `global://x`,
`historical:x` (with or without `|N`), `role` or `role:x`, and names the form to write, a role as
`${role:type}` or `${group:x}`. Values and `${...}` operands pass. It reads conditions where the
app does: the `condition` at the top of a page or a `__flow__.json`, and in a page's
`information`, as a list (`[left, comparator, right]`, chained by `&&` or `||`) or an object
(`left` and `right`, or the older `variable` and `value`).

`protocol.json` may declare its variables once:

```json
"variables": {
  "group": { "values": ["control", "treatment"], "description": "Study arm" },
  "checkin_time": { "default": "20:00" }
}
```

Declared `values` and `default` join the values found from file names when `resolved` is built,
so an arm with no directory of its own still gets an entry. Once a protocol declares any
variable, a `${global:...}` it does not declare is a warning. The app reads the same declaration
for defaults (`${global:checkin_time}` resolves to `20:00` while the variable is unset; an inline
default still wins). Declaring is optional.

## Media cache

Every release also carries `media.zip` (its processed images, videos and audio, plus
`media-cache.tsv`) and `text.zip` (everything else). A release takes any image or video whose
original content is unchanged from the newest earlier release's `media.zip` instead of processing it
again, but only if that release ran the same `media.sh`: the cache's key is `media.sh`'s SHA-256.

So how media is processed is changed in `media.sh` and nowhere else, and after such a change every
protocol's next release processes all its media again (for leia, about 3 minutes instead of about
36 seconds). Changes anywhere else in the action keep the cache. Up to v1.11.0 the key was
`action.yml`'s hash, so the first release after that version processes everything once.

## Upload order

`protocol.zip` is uploaded last, in its own step, after `manifest.json`, `bundle.json`,
`media.zip` and `text.zip`. Keep it that way. The trails cloud (azure-iac's `ProtocolReleasesSync`) offers a
release to the app as soon as it sees `protocol.zip`, and takes the app version the release needs
from the `manifest.json` already attached. A `manifest.json` that arrived after the zip would leave
the release offered to apps too old to run it until the next check.
