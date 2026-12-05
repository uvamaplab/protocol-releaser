#!/usr/bin/env python3
"""
The checks on a protocol before it is released: every .json under src, flows and home files too,
against the variable language and what the app reads in a flow. An error fails the release; a
warning is printed as a ::warning:: line. bundle.py, which runs after it, only builds bundle.json.

    lint.py <src directory>
"""
import json
import os
import sys

from bundle import PROTOCOL, VARIABLE, declared_variables, parse_token

# The namespaces a placeholder may read from (the language is described above VARIABLE in
# bundle.py); anything else never resolves, so it fails the release. code holds one name, env
# (the enrolled code document's env), so ${code} and ${code:study} fail too.
# ${role:type} is the participant's type role and ${group:x} the value of their group role under
# prefix x; the older ${role} and ${role:x} still resolve to the same, but warn.
NAMESPACES = {"global", "role", "group", "historical", "code"}
CODE_NAMES = {"env"}
TYPE_ROLE = "type"


def namespace_of(name):
    """The namespace of a variable name: "global:arm" gives "global", a bare "role" gives "role"."""
    return name.partition(":")[0].strip().lower()


def role_name(name):
    """What a role reference names after its colon, trimmed: "" for "role", "type" for "role:type"."""
    return name.partition(":")[2].lstrip("/").strip()


def written_form(reference):
    """
    The placeholder to write for a reference such as "global:x" or "role:hospital, uva": the type
    role as ${role:type} rather than ${role}, and the group role under x as ${group:x} rather than
    ${role:x}, its default kept; any other reference as it is.
    """
    name, default = parse_token(reference)
    if namespace_of(name) != "role":
        return "${" + reference + "}"
    role = role_name(name)
    name = f"role:{TYPE_ROLE}" if role.lower() in ("", TYPE_ROLE) else f"group:{role}"
    return "${" + name + ("" if default is None else f",{default}") + "}"


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


def lint_placeholders(rel, parsed, declared):
    """
    Every ${...} in the file, checked against the language: an unknown namespace (including the
    retired variant:), a name code: does not have, or a nested placeholder is an error, since the
    app would leave it as written; a global the protocol declares nothing about is a warning once
    it declares any, and so are the older ${role} and ${role:x}, now ${role:type} and ${group:x}.
    """
    errors, warnings = [], []
    for text in strings(parsed):
        if "${" in text and not VARIABLE.search(text):
            warnings.append(f'{rel}: "{text}" opens a placeholder it never closes')
        for token in VARIABLE.findall(text):
            if "${" in token:
                errors.append(f'{rel}: "${{{token}}}" nests one placeholder in another, which the language has no meaning for')
                continue
            name, _ = parse_token(token)
            namespace = namespace_of(name)
            if namespace not in NAMESPACES:
                errors.append(f'{rel}: "${{{token}}}" reads from "{namespace}", which is not a variable namespace ({", ".join(sorted(NAMESPACES))})')
            elif namespace == "code" and name.partition(":")[2].lstrip("/").strip().lower() not in CODE_NAMES:
                # As the app reads it (VariableRef.Parse): "code://env" is the older spelling of "code:env".
                errors.append(f'{rel}: "${{{token}}}" names nothing in "code", whose only variable is env (${{code:env}})')
            elif namespace == "role" and role_name(name).lower() != TYPE_ROLE:
                role = "the type role" if role_name(name) == "" else f"the group role under {role_name(name)}"
                warnings.append(f'{rel}: "${{{token}}}" is the older way to write {role}; write "{written_form(token)}" once manifest.json\'s min_app_version is an app that reads it and, in a $ref path, once the server does too')
            elif namespace in ("global", "group") and name.partition(":")[2].strip() == "":
                errors.append(f'{rel}: "${{{token}}}" names no variable')
            elif namespace == "global" and declared and name.lower() not in {key.lower() for key in declared}:
                warnings.append(f'{rel}: "${{{token}}}" is not declared in {PROTOCOL}\'s "variables"')
    return errors, warnings


# Where a flow page's element names its output, as the app reads it (digital-trails
# IFlowElement.Parse): the first of these keys the element has, matched case aside. The app saves
# an output under the namespace before its first colon (FlowOutputs), so the name is bare:
# "global:x", "historical:x", "role:", "linking:" or a flow-local name, which has no colon. Any
# other text before the first colon (trimmed, case aside, as VariableRef.NamespaceOf reads it)
# leaves the output a flow-local value that is silently not saved: "golbal:mood", "code:env".
# Nothing resolves a placeholder in it either, so "${global:x}" has the namespace "${global".
OUTPUT_NAME_KEYS = ("variablename", "variable_name", "variable")
OUTPUT_NAMESPACES = {"global", "historical", "role", "linking"}


def page_elements(parsed):
    """
    The elements whose outputs a flow page saves: the objects in the "elements" list at the top of
    the file, as the app reads a page (FlowPageModel.Elements). Elements in its "information"
    popup save nothing, and a "variable" anywhere else (a condition's left side, say) is not an
    output name.
    """
    if not isinstance(parsed, dict):
        return
    for key, value in parsed.items():
        if key.lower() == "elements" and isinstance(value, list):
            yield from (element for element in value if isinstance(element, dict))


def output_name(element):
    """The key an element names its output in and the name, or (None, None) for none."""
    for wanted in OUTPUT_NAME_KEYS:
        for key, value in element.items():
            if key.lower() == wanted:
                return key, value
    return None, None


def lint_output_names(rel, parsed):
    """
    An element's output name holding a placeholder is an error: the app takes the name as written,
    so it saves nothing ("${global:x}") or saves under the placeholder's text ("global:${global:arm}").
    So is one whose text before the first colon is not an output namespace ("golbal:mood"): a colon
    names the namespace an output is saved in, and the app never saves the rest.
    A historictext element is left alone: its "variable_name" names the history it shows, so the
    lint does not check it as an output name.
    """
    errors = []
    for index, element in enumerate(page_elements(parsed)):
        kind = next((value for key, value in element.items() if key.lower() == "type"), None)
        if isinstance(kind, str) and kind.lower() == "historictext":
            continue
        key, name = output_name(element)
        if not isinstance(name, str):
            continue
        if "${" in name:
            errors.append(f'{rel}: element {index} names its output "{name}" in "{key}", but the app reads an output name as written, never as a placeholder: output names take the bare form, such as global:x, historical:x or role:')
        elif ":" in name and namespace_of(name) not in OUTPUT_NAMESPACES:
            errors.append(f'{rel}: element {index} names its output "{name}" in "{key}", but "{namespace_of(name)}" is not an output namespace ({", ".join(sorted(OUTPUT_NAMESPACES))}): a colon in an output name names the namespace it is saved in, and a flow-local name has no colon')
    return errors


# Where the app reads a flow condition (digital-trails FlowPageModel and IFlowSource): the
# "condition" at the top of a page or of a flow's __flow__.json, and the one in a page's
# "information" popup, which the app parses but never evaluates. Keys match case aside, as the app
# deserializes them. A condition is a list, [left, comparator, right], chained by "&&" or "||" into
# [left, comparator, right, "&&", left, comparator, right] and so on, any other length being no
# condition at all; or an object with "left" and "right", or "variable" and "value", the older
# names for the same two sides (IFlowCondition.Parse, FlowCondition).
CONDITION_OPERAND_KEYS = {"left", "right", "variable", "value"}
# The namespaces whose bare names a condition operand reads as a variable in the app's develop
# branch (VariableRef.TryParseReference): "global:x", "global://x", "historical:x", "historical:x|7",
# "role" (the type role) and "role:x". App 3.5.0 reads only "global:" and "historical:", lower case.
BARE_NAMESPACES = {"global", "historical", "role"}


def conditions(parsed):
    """The conditions a file holds where the app reads one: at its top and in its "information"."""
    if not isinstance(parsed, dict):
        return
    for key, value in parsed.items():
        if key.lower() == "condition":
            yield value
        elif key.lower() == "information" and isinstance(value, dict):
            yield from (inner for name, inner in value.items() if name.lower() == "condition")


def condition_operands(condition):
    """The two sides of each comparison in a condition, as the app splits it."""
    if isinstance(condition, list):
        if len(condition) >= 3 and (len(condition) - 3) % 4 == 0:
            for start in range(0, len(condition), 4):
                yield condition[start]
                yield condition[start + 2]
    elif isinstance(condition, dict):
        yield from (value for key, value in condition.items() if key.lower() in CONDITION_OPERAND_KEYS)


def bare_name(operand):
    """
    The operand, trimmed, when the app reads it as a variable named bare, else None: text whose
    part before the first comma has a namespace a condition reads bare (before the first colon,
    trimmed, case aside) and a name after it, as VariableRef.Parse splits it. A role needs no name:
    a bare "role" is the type role. A placeholder is never bare, since its namespace starts "${".
    """
    if not isinstance(operand, str):
        return None
    text = operand.strip()
    namespace, _, name = text.partition(",")[0].partition(":")
    namespace = namespace.strip().lower()
    if namespace in BARE_NAMESPACES and (namespace == "role" or name.lstrip("/").strip()):
        return text
    return None


def lint_conditions(rel, parsed):
    """
    A condition operand naming a variable bare ("global:x") is a warning: protocols are moving to
    "${global:x}", the notation for reading a value, but app 3.5.0 reads no ${...} in a condition,
    so a protocol switches only once its manifest.json's min_app_version reaches the first app
    release that does (digital-trails #823 and #835).
    """
    warnings = []
    for condition in conditions(parsed):
        for operand in condition_operands(condition):
            name = bare_name(operand)
            if name is not None:
                warnings.append(f'{rel}: a condition names the variable "{name}" bare; write "{written_form(name)}" and set manifest.json\'s min_app_version to the first app release that reads it in conditions (3.5.0 does not)')
    return list(dict.fromkeys(warnings))


def every_json(src):
    """Every .json under src, as paths relative to it: flows and home files too, not only what the refs reach."""
    for root, _, names in os.walk(src):
        for name in names:
            if name.lower().endswith(".json"):
                yield os.path.relpath(os.path.join(root, name), src).replace(os.sep, "/")


def declarations(src):
    """protocol.json's declared variables, or none when it is missing or not valid JSON, which bundle.py fails the release on."""
    full = os.path.join(src, PROTOCOL)
    if not os.path.isfile(full):
        return {}
    with open(full, encoding="utf-8-sig") as handle:
        try:
            return declared_variables(json.load(handle))
        except json.JSONDecodeError:
            return {}


def lint_files(src):
    """
    The errors and warnings for every .json under src, file by file in path order. A file that is
    not valid JSON is a warning and is not checked: the app reads a flow or home file on its own
    terms, and a file the refs reach is bundle.py's to refuse.
    """
    declared = declarations(src)
    errors, warnings = [], []
    for rel in sorted(every_json(src)):
        with open(os.path.join(src, rel), encoding="utf-8-sig") as handle:
            try:
                parsed = json.load(handle)
            except json.JSONDecodeError as error:
                warnings.append(f"{rel} is not valid JSON: {error}")
                continue
        file_errors, file_warnings = lint_placeholders(rel, parsed, declared)
        errors.extend(file_errors)
        errors.extend(lint_output_names(rel, parsed))
        warnings.extend(file_warnings)
        warnings.extend(lint_conditions(rel, parsed))
    return errors, warnings


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: lint.py <src directory>")
    errors, warnings = lint_files(os.path.normpath(sys.argv[1]))
    if errors:
        sys.exit("\n".join(errors))
    for warning in warnings:
        print(f"::warning::{warning}")


if __name__ == "__main__":
    main()
