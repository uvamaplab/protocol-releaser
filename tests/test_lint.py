"""
Tests for bundle.py's lint of the variable language. Run from the repository root:

    uv run python -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bundle  # noqa: E402


def lint(*texts, declared=None):
    """The errors and warnings for a file whose strings are texts."""
    return bundle.lint_placeholders("flow.json", {"elements": [{"text": text} for text in texts]}, declared or {})


class ProtocolDir:
    """A protocol's src directory in a temporary directory, from {relative path: JSON value}."""

    def __init__(self, files):
        self._temp = tempfile.TemporaryDirectory()
        self.src = self._temp.name
        for rel, content in files.items():
            full = os.path.join(self.src, *rel.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as handle:
                json.dump(content, handle)

    def __enter__(self):
        return self.src

    def __exit__(self, *_):
        self._temp.cleanup()


class CodeEnvTests(unittest.TestCase):
    def test_code_env_passes(self):
        for text in ["${code:env}", "${code:env,prod}", "${ code : ENV , prod }", "${CODE:Env}", "${code://env}", "api-${code:env}.example.org"]:
            with self.subTest(text=text):
                self.assertEqual(lint(text), ([], []))

    def test_any_other_code_name_fails(self):
        for text in ["${code}", "${code:}", "${code:study}", "${code:study,prod}", "${ code : Study }", "${code:env|7}"]:
            with self.subTest(text=text):
                errors, warnings = lint(text)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'"{text}"', errors[0])
                self.assertIn("only variable is env", errors[0])
                self.assertEqual(warnings, [])

    def test_code_env_is_never_reported_as_undeclared(self):
        declared = bundle.declared_variables({"variables": {"arm": {"values": ["a", "b"]}}})
        self.assertEqual(lint("${code:env}", declared=declared), ([], []))

    def test_a_release_with_code_env_bundles(self):
        files = {"protocol.json": {"name": "${code:env,prod}", "flows": "flow://intro"}, "flows/intro/1.json": {"elements": [{"type": "text", "text": "${code:env}"}]}}
        with ProtocolDir(files) as src:
            _, _, warnings = bundle.collect(src)
        self.assertEqual(warnings, [])

    def test_a_release_with_an_unknown_code_name_fails(self):
        files = {"protocol.json": {"name": "study"}, "flows/intro/1.json": {"elements": [{"type": "text", "text": "${code:study}"}]}}
        with ProtocolDir(files) as src, self.assertRaises(SystemExit) as failed:
            bundle.collect(src)
        self.assertIn('flows/intro/1.json: "${code:study}"', str(failed.exception.code))

    def test_a_ref_path_with_code_env_resolves_per_file_found(self):
        # Like any other variable in a path: its values are the file names the pattern matches and
        # the default, and "" (unset) resolves only through the default.
        files = {
            "protocol.json": {"settings": {"type": "ref", "path": "settings/${code:env,prod}.json"}},
            "settings/prod.json": {"api": "prod"},
            "settings/test.json": {"api": "test"},
        }
        with ProtocolDir(files) as src:
            found, values, _ = bundle.collect(src)
        names, resolved = bundle.resolve_all(found, values)
        self.assertEqual(names, ["code:env"])
        self.assertEqual(values, {"code:env": {"prod", "test"}})
        self.assertEqual({key: json.loads(text)["settings"]["api"] for key, text in resolved.items()}, {"prod": "prod", "test": "test", "": "prod"})

    def test_a_ref_path_with_code_env_and_no_default_has_no_unset_entry(self):
        files = {
            "protocol.json": {"settings": {"type": "ref", "path": "settings/${code:env}.json"}},
            "settings/prod.json": {"api": "prod"},
            "settings/test.json": {"api": "test"},
        }
        with ProtocolDir(files) as src:
            found, values, _ = bundle.collect(src)
        _, resolved = bundle.resolve_all(found, values)
        self.assertEqual(sorted(resolved), ["prod", "test"])


class NamespaceTests(unittest.TestCase):
    """The namespaces #14 lints, unchanged by code:."""

    def test_known_namespaces_pass(self):
        for text in ["${global:arm}", "${global:arm, control}", "${ GLOBAL : Arm }", "${role}", "${role:hospital}", "${historical:mood}", "${historical:mood|7}"]:
            with self.subTest(text=text):
                self.assertEqual(lint(text), ([], []))

    def test_unknown_namespaces_fail(self):
        for text in ["${variant:arm}", "${env}", "${study:code}", "${random_time,15:00}"]:
            with self.subTest(text=text):
                errors, _ = lint(text)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("which is not a variable namespace (code, global, historical, role)", errors[0])

    def test_a_global_naming_nothing_fails(self):
        for text in ["${global}", "${global:}", "${global: ,x}"]:
            with self.subTest(text=text):
                errors, _ = lint(text)
                self.assertEqual(errors, [f'flow.json: "{text}" names no variable'])

    def test_a_nested_placeholder_fails(self):
        errors, _ = lint("${global:${global:arm}}")
        self.assertEqual(len(errors), 1)
        self.assertIn("nests one placeholder in another", errors[0])

    def test_an_unclosed_placeholder_warns(self):
        self.assertEqual(lint("hello ${global:arm"), ([], ['flow.json: "hello ${global:arm" opens a placeholder it never closes']))

    def test_an_undeclared_global_warns_once_any_is_declared(self):
        declared = bundle.declared_variables({"variables": {"arm": {"values": ["a", "b"]}}})
        self.assertEqual(lint("${global:ARM}", declared=declared), ([], []))
        self.assertEqual(lint("${global:other}", declared=declared)[1], ['flow.json: "${global:other}" is not declared in protocol.json\'s "variables"'])
        self.assertEqual(lint("${global:other}"), ([], []))


def page(*elements, **rest):
    return {"elements": list(elements), **rest}


class OutputNameTests(unittest.TestCase):
    def test_a_placeholder_as_an_output_name_fails(self):
        for name in ["${global:x}", "${historical:x}", "${role}", "${role:hospital}", "${global:x,a}", "global:${global:arm}", "${global:x"]:
            with self.subTest(name=name):
                errors = bundle.lint_output_names("page.json", page({"type": "text", "text": "hi"}, {"type": "entry", "variable_name": name}))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'page.json: element 1 names its output "{name}" in "variable_name"', errors[0])
                self.assertIn("output names take the bare form, such as global:x", errors[0])

    def test_every_key_the_app_reads_is_checked_case_aside(self):
        for key in ["variable_name", "VariableName", "variable", "Variable_Name", "VARIABLE"]:
            with self.subTest(key=key):
                errors = bundle.lint_output_names("page.json", page({"type": "entry", key: "${global:x}"}))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'in "{key}"', errors[0])

    def test_the_elements_key_is_matched_case_aside(self):
        self.assertEqual(len(bundle.lint_output_names("page.json", {"Elements": [{"type": "entry", "variable_name": "${global:x}"}]})), 1)

    def test_bare_output_names_pass(self):
        for name in ["global:x", "historical:x", "role:", "role:hospital", "linking:", "answer", "", None, 3]:
            with self.subTest(name=name):
                self.assertEqual(bundle.lint_output_names("page.json", page({"type": "entry", "variable_name": name})), [])

    def test_an_unknown_namespace_as_an_output_name_fails(self):
        for name, namespace in [("golbal:mood", "golbal"), ("foo:x", "foo"), ("code:env", "code"), ("variant:arm", "variant"), ("Hist orical:x", "hist orical"), (":x", ""), ("foo:", "foo"), ("Foo:global:x", "foo")]:
            with self.subTest(name=name):
                errors = bundle.lint_output_names("page.json", page({"type": "text", "text": "hi"}, {"type": "entry", "variable_name": name}))
                self.assertEqual(errors, [f'page.json: element 1 names its output "{name}" in "variable_name", but "{namespace}" is not an output namespace (global, historical, linking, role): a colon in an output name names the namespace it is saved in, and a flow-local name has no colon'])

    def test_every_output_namespace_passes_case_aside(self):
        for namespace in ["global", "historical", "role", "linking"]:
            for written in [namespace, namespace.upper(), namespace.title(), f" {namespace.title()} "]:
                for name in [f"{written}:", f"{written}:x", f"{written}://x"]:
                    with self.subTest(name=name):
                        self.assertEqual(bundle.lint_output_names("page.json", page({"type": "entry", "variable_name": name})), [])

    def test_the_namespace_is_the_text_before_the_first_colon(self):
        # The app saves "global:a:b" as the global "a:b" (FlowOutputs strips up to the first colon).
        self.assertEqual(bundle.lint_output_names("page.json", page({"type": "entry", "variable_name": "global:a:b"})), [])

    def test_a_flow_local_name_has_no_colon_and_passes(self):
        for name in ["answer", "mood_today", "golbal", "foo", "code", "linking", "x|7", "a b"]:
            with self.subTest(name=name):
                self.assertEqual(bundle.lint_output_names("page.json", page({"type": "entry", "variable_name": name})), [])

    def test_a_placeholder_output_name_is_reported_once(self):
        # "${foo:x}" also has an unknown namespace ("${foo"), but one mistake gets one message.
        errors = bundle.lint_output_names("page.json", page({"type": "entry", "variable_name": "${foo:x}"}))
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("never as a placeholder", errors[0])

    def test_only_the_key_the_app_reads_counts(self):
        # The app takes VariableName, then variable_name, then variable: the first the element has.
        element = {"type": "entry", "variable_name": "global:x", "variable": "${global:y}"}
        self.assertEqual(bundle.lint_output_names("page.json", page(element)), [])

    def test_a_condition_reading_a_placeholder_passes(self):
        conditions = [
            {"variable": "${global:x}", "value": "a"},
            {"left": "${global:x}", "comparator": "=", "right": "a"},
            ["${global:x}", "=", "a"],
            ["${code:env,prod}", "=", "prod", "and", "${historical:x|7}", "any", "a"],
        ]
        for condition in conditions:
            with self.subTest(condition=condition):
                parsed = page({"type": "entry", "variable_name": "global:x"}, condition=condition, information={"condition": condition, "elements": []})
                self.assertEqual(bundle.lint_output_names("page.json", parsed), [])
                self.assertEqual(bundle.lint_output_names("__flow__.json", {"mode": "sequential", "condition": condition}), [])

    def test_the_same_key_outside_an_element_passes(self):
        for parsed in [
            {"variable": "${global:x}"},
            {"variable_name": "${global:x}", "elements": []},
            [{"type": "entry", "variable_name": "${global:x}"}],
            {"home": {"element": {"type": "list", "elements": [{"type": "button", "variable": "${global:x}"}]}}},
            page({"type": "buttons", "buttons": ["a"], "options": {"variable": "${global:x}"}}),
            page(information={"elements": [{"type": "entry", "variable_name": "${global:x}"}]}),
        ]:
            with self.subTest(parsed=parsed):
                self.assertEqual(bundle.lint_output_names("file.json", parsed), [])

    def test_an_unknown_namespace_outside_an_output_name_passes(self):
        for parsed in [
            page({"type": "entry", "variable_name": "global:x"}, condition=["foo:x", "=", "a"], information={"condition": {"variable": "golbal:x", "value": "a"}, "elements": []}),
            {"mode": "sequential", "condition": {"left": "foo:x", "comparator": "=", "right": "a:b"}},
            {"variable": "foo:x"},
            {"variable_name": "foo:x", "elements": []},
            {"home": {"element": {"type": "list", "elements": [{"type": "button", "variable": "foo:x"}]}}},
            page({"type": "buttons", "buttons": ["a:b"], "options": {"variable": "foo:x"}}),
            page(information={"elements": [{"type": "entry", "variable_name": "foo:x"}]}),
            page({"type": "text", "text": "Time: 15:00"}, {"type": "entry", "name": "foo:x", "OutputName": "foo:x", "output_name": "foo:x"}),
            page({"type": "entry", "variable_name": "global:x", "variable": "foo:y"}),
        ]:
            with self.subTest(parsed=parsed):
                self.assertEqual(bundle.lint_output_names("file.json", parsed), [])

    def test_a_historictext_element_may_name_its_history_as_a_placeholder(self):
        for kind in ["historictext", "HistoricText"]:
            with self.subTest(kind=kind):
                self.assertEqual(bundle.lint_output_names("page.json", page({"type": kind, "variable_name": "${historical:mood|7}"})), [])

    def test_a_historictext_element_is_found_by_its_type_key_case_aside(self):
        # The app reads "type" case aside (IFlowElement.Parse), so "Type" makes a historictext too.
        for type_key in ["Type", "TYPE"]:
            for name in ["${historical:mood|7}", "golbal:mood"]:
                with self.subTest(type_key=type_key, name=name):
                    self.assertEqual(bundle.lint_output_names("page.json", page({type_key: "HistoricText", "variable_name": name})), [])

    def test_a_historictext_element_is_not_held_to_the_output_namespaces(self):
        # Its "variable_name" names the history it shows, so the lint does not check it as an output name.
        self.assertEqual(bundle.lint_output_names("page.json", page({"type": "historictext", "variable_name": "foo:mood|7"})), [])

    def test_a_release_with_a_placeholder_output_name_fails(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/1.json": page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "${global:arm}"}, condition=["${global:arm}", "=", "a"]),
        }
        with ProtocolDir(files) as src, self.assertRaises(SystemExit) as failed:
            bundle.collect(src)
        self.assertEqual(str(failed.exception.code).count("\n"), 0, failed.exception.code)
        self.assertIn('flows/intro/1.json: element 0 names its output "${global:arm}"', str(failed.exception.code))

    def test_a_release_with_bare_output_names_bundles(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/1.json": page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "global:arm"}, condition={"variable": "${global:arm}", "value": "a"}),
        }
        with ProtocolDir(files) as src:
            _, _, warnings = bundle.collect(src)
        self.assertEqual(warnings, [])

    def test_a_release_with_an_unknown_output_namespace_fails(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/1.json": page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "golbal:mood"}),
        }
        with ProtocolDir(files) as src, self.assertRaises(SystemExit) as failed:
            bundle.collect(src)
        self.assertEqual(str(failed.exception.code).count("\n"), 0, failed.exception.code)
        self.assertIn('flows/intro/1.json: element 0 names its output "golbal:mood" in "variable_name", but "golbal" is not an output namespace', str(failed.exception.code))


if __name__ == "__main__":
    unittest.main()
