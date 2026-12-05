"""
Tests for lint.py, the lint of the variable language, and for how bundle.py builds with code:env.
Run from the repository root:

    uv run python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bundle  # noqa: E402
import lint  # noqa: E402


def lint_texts(*texts, declared=None):
    """The errors and warnings for a file whose strings are texts."""
    return lint.lint_placeholders("flow.json", {"elements": [{"text": text} for text in texts]}, declared or {})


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
                self.assertEqual(lint_texts(text), ([], []))

    def test_any_other_code_name_fails(self):
        for text in ["${code}", "${code:}", "${code:study}", "${code:study,prod}", "${ code : Study }", "${code:env|7}"]:
            with self.subTest(text=text):
                errors, warnings = lint_texts(text)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'"{text}"', errors[0])
                self.assertIn("only variable is env", errors[0])
                self.assertEqual(warnings, [])

    def test_code_env_is_never_reported_as_undeclared(self):
        declared = bundle.declared_variables({"variables": {"arm": {"values": ["a", "b"]}}})
        self.assertEqual(lint_texts("${code:env}", declared=declared), ([], []))

    def test_a_release_with_code_env_passes_and_bundles(self):
        files = {"protocol.json": {"name": "${code:env,prod}", "flows": "flow://intro"}, "flows/intro/1.json": {"elements": [{"type": "text", "text": "${code:env}"}]}}
        with ProtocolDir(files) as src:
            self.assertEqual(lint.lint_files(src), ([], []))
            _, _, warnings = bundle.collect(src)
        self.assertEqual(warnings, [])

    def test_a_release_with_an_unknown_code_name_fails(self):
        files = {"protocol.json": {"name": "study"}, "flows/intro/1.json": {"elements": [{"type": "text", "text": "${code:study}"}]}}
        with ProtocolDir(files) as src:
            errors, _ = lint.lint_files(src)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn('flows/intro/1.json: "${code:study}"', errors[0])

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
        for text in ["${global:arm}", "${global:arm, control}", "${ GLOBAL : Arm }", "${role:type}", "${group:hospital}", "${historical:mood}", "${historical:mood|7}"]:
            with self.subTest(text=text):
                self.assertEqual(lint_texts(text), ([], []))

    def test_unknown_namespaces_fail(self):
        for text in ["${variant:arm}", "${env}", "${study:code}", "${random_time,15:00}"]:
            with self.subTest(text=text):
                errors, _ = lint_texts(text)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("which is not a variable namespace (code, global, group, historical, role)", errors[0])

    def test_a_global_naming_nothing_fails(self):
        for text in ["${global}", "${global:}", "${global: ,x}"]:
            with self.subTest(text=text):
                errors, _ = lint_texts(text)
                self.assertEqual(errors, [f'flow.json: "{text}" names no variable'])

    def test_a_nested_placeholder_fails(self):
        errors, _ = lint_texts("${global:${global:arm}}")
        self.assertEqual(len(errors), 1)
        self.assertIn("nests one placeholder in another", errors[0])

    def test_an_unclosed_placeholder_warns(self):
        self.assertEqual(lint_texts("hello ${global:arm"), ([], ['flow.json: "hello ${global:arm" opens a placeholder it never closes']))

    def test_an_undeclared_global_warns_once_any_is_declared(self):
        declared = bundle.declared_variables({"variables": {"arm": {"values": ["a", "b"]}}})
        self.assertEqual(lint_texts("${global:ARM}", declared=declared), ([], []))
        self.assertEqual(lint_texts("${global:other}", declared=declared)[1], ['flow.json: "${global:other}" is not declared in protocol.json\'s "variables"'])
        self.assertEqual(lint_texts("${global:other}"), ([], []))

    def test_a_release_reads_its_declared_variables_from_protocol_json(self):
        files = {"protocol.json": {"variables": {"arm": {"values": ["a", "b"]}}}, "flows/intro/1.json": {"elements": [{"type": "text", "text": "${global:arm} ${global:other}"}]}}
        with ProtocolDir(files) as src:
            self.assertEqual(lint.lint_files(src), ([], ['flows/intro/1.json: "${global:other}" is not declared in protocol.json\'s "variables"']))


def page(*elements, **rest):
    return {"elements": list(elements), **rest}


class OutputNameTests(unittest.TestCase):
    def test_a_placeholder_as_an_output_name_fails(self):
        for name in ["${global:x}", "${historical:x}", "${role}", "${role:hospital}", "${global:x,a}", "global:${global:arm}", "${global:x"]:
            with self.subTest(name=name):
                errors = lint.lint_output_names("page.json", page({"type": "text", "text": "hi"}, {"type": "entry", "variable_name": name}))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'page.json: element 1 names its output "{name}" in "variable_name"', errors[0])
                self.assertIn("output names take the bare form, such as global:x", errors[0])

    def test_every_key_the_app_reads_is_checked_case_aside(self):
        for key in ["variable_name", "VariableName", "variable", "Variable_Name", "VARIABLE"]:
            with self.subTest(key=key):
                errors = lint.lint_output_names("page.json", page({"type": "entry", key: "${global:x}"}))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'in "{key}"', errors[0])

    def test_the_elements_key_is_matched_case_aside(self):
        self.assertEqual(len(lint.lint_output_names("page.json", {"Elements": [{"type": "entry", "variable_name": "${global:x}"}]})), 1)

    def test_bare_output_names_pass(self):
        for name in ["global:x", "historical:x", "role:", "role:hospital", "linking:", "answer", "", None, 3]:
            with self.subTest(name=name):
                self.assertEqual(lint.lint_output_names("page.json", page({"type": "entry", "variable_name": name})), [])

    def test_an_unknown_namespace_as_an_output_name_fails(self):
        for name, namespace in [("golbal:mood", "golbal"), ("foo:x", "foo"), ("code:env", "code"), ("variant:arm", "variant"), ("Hist orical:x", "hist orical"), (":x", ""), ("foo:", "foo"), ("Foo:global:x", "foo")]:
            with self.subTest(name=name):
                errors = lint.lint_output_names("page.json", page({"type": "text", "text": "hi"}, {"type": "entry", "variable_name": name}))
                self.assertEqual(errors, [f'page.json: element 1 names its output "{name}" in "variable_name", but "{namespace}" is not an output namespace (global, historical, linking, role): a colon in an output name names the namespace it is saved in, and a flow-local name has no colon'])

    def test_every_output_namespace_passes_case_aside(self):
        for namespace in ["global", "historical", "role", "linking"]:
            for written in [namespace, namespace.upper(), namespace.title(), f" {namespace.title()} "]:
                for name in [f"{written}:", f"{written}:x", f"{written}://x"]:
                    with self.subTest(name=name):
                        self.assertEqual(lint.lint_output_names("page.json", page({"type": "entry", "variable_name": name})), [])

    def test_the_namespace_is_the_text_before_the_first_colon(self):
        # The app saves "global:a:b" as the global "a:b" (FlowOutputs strips up to the first colon).
        self.assertEqual(lint.lint_output_names("page.json", page({"type": "entry", "variable_name": "global:a:b"})), [])

    def test_a_flow_local_name_has_no_colon_and_passes(self):
        for name in ["answer", "mood_today", "golbal", "foo", "code", "linking", "x|7", "a b"]:
            with self.subTest(name=name):
                self.assertEqual(lint.lint_output_names("page.json", page({"type": "entry", "variable_name": name})), [])

    def test_a_placeholder_output_name_is_reported_once(self):
        # "${foo:x}" also has an unknown namespace ("${foo"), but one mistake gets one message.
        errors = lint.lint_output_names("page.json", page({"type": "entry", "variable_name": "${foo:x}"}))
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("never as a placeholder", errors[0])

    def test_only_the_key_the_app_reads_counts(self):
        # The app takes VariableName, then variable_name, then variable: the first the element has.
        element = {"type": "entry", "variable_name": "global:x", "variable": "${global:y}"}
        self.assertEqual(lint.lint_output_names("page.json", page(element)), [])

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
                self.assertEqual(lint.lint_output_names("page.json", parsed), [])
                self.assertEqual(lint.lint_output_names("__flow__.json", {"mode": "sequential", "condition": condition}), [])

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
                self.assertEqual(lint.lint_output_names("file.json", parsed), [])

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
                self.assertEqual(lint.lint_output_names("file.json", parsed), [])

    def test_a_historictext_element_may_name_its_history_as_a_placeholder(self):
        for kind in ["historictext", "HistoricText"]:
            with self.subTest(kind=kind):
                self.assertEqual(lint.lint_output_names("page.json", page({"type": kind, "variable_name": "${historical:mood|7}"})), [])

    def test_a_historictext_element_is_found_by_its_type_key_case_aside(self):
        # The app reads "type" case aside (IFlowElement.Parse), so "Type" makes a historictext too.
        for type_key in ["Type", "TYPE"]:
            for name in ["${historical:mood|7}", "golbal:mood"]:
                with self.subTest(type_key=type_key, name=name):
                    self.assertEqual(lint.lint_output_names("page.json", page({type_key: "HistoricText", "variable_name": name})), [])

    def test_a_historictext_element_is_not_held_to_the_output_namespaces(self):
        # Its "variable_name" names the history it shows, so the lint does not check it as an output name.
        self.assertEqual(lint.lint_output_names("page.json", page({"type": "historictext", "variable_name": "foo:mood|7"})), [])

    def test_a_release_with_a_placeholder_output_name_fails(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/1.json": page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "${global:arm}"}, condition=["${global:arm}", "=", "a"]),
        }
        with ProtocolDir(files) as src:
            errors, _ = lint.lint_files(src)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn('flows/intro/1.json: element 0 names its output "${global:arm}"', errors[0])

    def test_a_release_with_bare_output_names_passes(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/1.json": page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "global:arm"}, condition={"variable": "${global:arm}", "value": "a"}),
        }
        with ProtocolDir(files) as src:
            self.assertEqual(lint.lint_files(src), ([], []))

    def test_a_release_with_an_unknown_output_namespace_fails(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/1.json": page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "golbal:mood"}),
        }
        with ProtocolDir(files) as src:
            errors, _ = lint.lint_files(src)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn('flows/intro/1.json: element 0 names its output "golbal:mood" in "variable_name", but "golbal" is not an output namespace', errors[0])


BARE = ["global:x", "global://x", "historical:x", "historical:x|7", "role", "role:", "role:hospital", " Global : X ", "GLOBAL://x", "Historical:Mood|7", "ROLE", "role:hospital, uva"]
PLACEHOLDERS = ["${global:x}", "${global://x}", "${historical:x}", "${historical:x|7}", "${role}", "${role:hospital}", "${ global:x , a }", " ${global:x} ", "${code:env,prod}"]
VALUES = ["a", "", "15:00", "answer", "code:env", "linking:x", "golbal:x", "foo:x", "global", "global:", "historical", "historical:", "${global:x", "${global:x}${global:y}", 3, 2.5, True, None, ["global:x"], [], {"global:x": 1}]


def conditions_page(condition, **rest):
    return page({"type": "buttons", "buttons": ["a", "b"], "variable_name": "global:x"}, condition=condition, **rest)


class ConditionTests(unittest.TestCase):
    def assertWarnsOf(self, parsed, names, rel="page.json"):
        warnings = lint.lint_conditions(rel, parsed)
        self.assertEqual([warning.split('"')[1] for warning in warnings], names, warnings)

    def test_a_bare_name_warns_on_either_side(self):
        for name in BARE:
            with self.subTest(name=name):
                self.assertWarnsOf(conditions_page([name, "=", "a"]), [name.strip()])
                self.assertWarnsOf(conditions_page(["a", "=", name]), [name.strip()])

    def test_the_warning_names_the_file_and_the_placeholder_to_write(self):
        self.assertEqual(
            lint.lint_conditions("flows/intro/1.json", conditions_page([" global:x ", "=", "a"])),
            ['flows/intro/1.json: a condition names the variable "global:x" bare; write "${global:x}" and set manifest.json\'s min_app_version to the first app release that reads it in conditions (3.5.0 does not)'],
        )

    def test_a_placeholder_passes(self):
        for name in PLACEHOLDERS:
            with self.subTest(name=name):
                self.assertWarnsOf(conditions_page([name, "=", "a"]), [])
                self.assertWarnsOf(conditions_page({"left": name, "comparator": "=", "right": name}), [])

    def test_a_value_passes(self):
        for value in VALUES:
            with self.subTest(value=value):
                self.assertWarnsOf(conditions_page([value, "=", value]), [])
                self.assertWarnsOf(conditions_page({"variable": value, "value": value}), [])

    def test_every_comparison_in_a_chain_is_read(self):
        chain = ["global:a", "=", "x", "&&", "${global:b}", "=", "historical:c|7", "||", "d", "count>", "role"]
        self.assertWarnsOf(conditions_page(chain), ["global:a", "historical:c|7", "role"])
        # The comparator and the conjunction are not operands.
        self.assertWarnsOf(conditions_page(["${global:a}", "global:b", "a", "role", "${global:c}", "=", "c"]), [])

    def test_a_list_of_any_other_length_is_no_condition(self):
        for condition in [["global:x"], ["global:x", "="], ["global:x", "=", "a", "&&"], ["global:x", "=", "a", "&&", "global:y"], ["global:x", "=", "a", "&&", "global:y", "="], []]:
            with self.subTest(condition=condition):
                self.assertWarnsOf(conditions_page(condition), [])

    def test_every_side_of_the_object_form_is_read_case_aside(self):
        for left, right in [("left", "right"), ("variable", "value"), ("Left", "RIGHT"), ("Variable", "VALUE")]:
            with self.subTest(left=left, right=right):
                self.assertWarnsOf(conditions_page({left: "global:x", "comparator": "=", right: "role:y"}), ["global:x", "role:y"])
        self.assertWarnsOf(conditions_page({"comparator": "global:x", "name": "global:y"}), [])

    def test_a_flow_condition_is_read(self):
        for condition in [["global:x", "count=", 0], {"left": "global:x", "comparator": "=", "right": "a"}]:
            with self.subTest(condition=condition):
                self.assertWarnsOf({"mode": "sequential", "take": 1, "condition": condition}, ["global:x"], rel="flows/a/__flow__.json")
                self.assertWarnsOf({"mode": "selection", "Condition": condition}, ["global:x"], rel="flows/a/__flow__.json")

    def test_a_page_and_its_information_are_read_case_aside(self):
        self.assertWarnsOf(conditions_page(["global:x", "=", "a"], information={"elements": [], "condition": ["role", "=", "a"]}), ["global:x", "role"])
        self.assertWarnsOf({"Condition": ["global:x", "=", "a"], "Information": {"Condition": {"variable": "role", "value": "a"}}}, ["global:x", "role"])

    def test_a_condition_anywhere_else_is_not_read(self):
        for parsed in [
            {"jobs": {"job_1": {"condition": ["global:x", ">", "1"]}}},
            page({"type": "text", "text": "hi", "condition": ["global:x", "=", "a"]}),
            {"information": [{"condition": ["global:x", "=", "a"]}]},
            {"information": {"elements": [{"condition": ["global:x", "=", "a"]}]}},
            [{"condition": ["global:x", "=", "a"]}],
            {"conditions": ["global:x", "=", "a"]},
            {"condition": "global:x"},
        ]:
            with self.subTest(parsed=parsed):
                self.assertWarnsOf(parsed, [])

    def test_one_warning_per_name_in_a_file(self):
        self.assertWarnsOf(conditions_page(["global:x", "=", "a", "||", "global:x", "=", "b"], information={"condition": ["global:x", "=", "c"]}), ["global:x"])

    def test_a_release_with_bare_condition_names_passes_with_warnings(self):
        files = {
            "protocol.json": {"name": "study"},
            "flows/intro/__flow__.json": {"mode": "sequential", "condition": ["global:arm", "count=", 0]},
            "flows/intro/1.json": conditions_page({"variable": "historical:mood|7", "comparator": "any", "value": "low"}),
            "flows/intro/2.json": conditions_page(["${global:arm}", "=", "a"]),
        }
        with ProtocolDir(files) as src:
            errors, warnings = lint.lint_files(src)
        self.assertEqual(errors, [])
        self.assertEqual([warning.split('"')[0:2] for warning in warnings], [["flows/intro/1.json: a condition names the variable ", "historical:mood|7"], ["flows/intro/__flow__.json: a condition names the variable ", "global:arm"]])

    def test_main_prints_the_warning_and_bundle_does_not(self):
        files = {"protocol.json": {"name": "study"}, "flows/intro/1.json": conditions_page(["role", "=", "a"])}
        warning = '::warning::flows/intro/1.json: a condition names the variable "role" bare; write "${role:type}"'
        with ProtocolDir(files) as src, tempfile.TemporaryDirectory() as out:
            with mock.patch.object(sys, "argv", ["lint.py", src]), contextlib.redirect_stdout(io.StringIO()) as linted:
                lint.main()
            bundle_path = os.path.join(out, "bundle.json")
            with mock.patch.object(sys, "argv", ["bundle.py", src, bundle_path]), contextlib.redirect_stdout(io.StringIO()) as bundled:
                bundle.main()
            self.assertTrue(os.path.isfile(bundle_path))
        self.assertIn(warning, linted.getvalue())
        self.assertNotIn("::warning::", bundled.getvalue())


class LintFilesTests(unittest.TestCase):
    def test_main_fails_with_every_error_and_prints_no_warning(self):
        files = {
            "protocol.json": {"name": "${variant:arm}"},
            "flows/intro/1.json": page({"type": "entry", "variable_name": "golbal:mood"}, condition=["global:x", "=", "a"]),
        }
        with ProtocolDir(files) as src:
            errors, warnings = lint.lint_files(src)
            with mock.patch.object(sys, "argv", ["lint.py", src]), contextlib.redirect_stdout(io.StringIO()) as printed, self.assertRaises(SystemExit) as failed:
                lint.main()
        self.assertEqual(len(errors), 2, errors)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertEqual(failed.exception.code, "\n".join(errors))
        self.assertEqual(printed.getvalue(), "")

    def test_a_file_that_is_not_json_is_a_warning_and_is_not_checked(self):
        files = {"protocol.json": {"name": "study"}}
        with ProtocolDir(files) as src:
            with open(os.path.join(src, "flow.json"), "w", encoding="utf-8") as handle:
                handle.write('{"elements": [{"variable_name": "${variant:arm}"}')
            errors, warnings = lint.lint_files(src)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1, warnings)
        self.assertTrue(warnings[0].startswith("flow.json is not valid JSON: "), warnings)


class RoleTypeAndGroupTests(unittest.TestCase):
    def test_role_type_and_group_pass(self):
        for text in ["${role:type}", "${ Role : TYPE }", "${role://type}", "${role:type,admin}", "${group:hospital}", "${GROUP : Hospital , uva}", "${group://site}", "sites/${group:site}/${role:type}.json"]:
            with self.subTest(text=text):
                self.assertEqual(lint_texts(text), ([], []))

    def test_the_older_type_role_warns_with_role_type(self):
        for text, written in [("${role}", "${role:type}"), ("${role:}", "${role:type}"), ("${ ROLE }", "${role:type}"), ("${role, admin}", "${role:type,admin}"), ("home/${role}.json", "${role:type}")]:
            with self.subTest(text=text):
                errors, warnings = lint_texts(text)
                self.assertEqual(errors, [])
                self.assertEqual(len(warnings), 1, warnings)
                self.assertIn(f'is the older way to write the type role; write "{written}"', warnings[0])

    def test_the_older_group_role_warns_with_group(self):
        for text, written in [("${role:hospital}", "${group:hospital}"), ("${ Role : Hospital , uva }", "${group:Hospital,uva}"), ("${role://site}", "${group:site}"), ("${role:types}", "${group:types}")]:
            with self.subTest(text=text):
                errors, warnings = lint_texts(text)
                self.assertEqual(errors, [])
                self.assertEqual(len(warnings), 1, warnings)
                self.assertIn('is the older way to write the group role under ', warnings[0])
                self.assertIn(f'; write "{written}"', warnings[0])

    def test_the_warning_names_the_file_the_old_and_the_new_form(self):
        self.assertEqual(lint_texts("${role:hospital}")[1], ['flow.json: "${role:hospital}" is the older way to write the group role under hospital; write "${group:hospital}" once manifest.json\'s min_app_version is an app that reads it and, in a $ref path, once the server does too'])
        self.assertEqual(lint_texts("${role}")[1], ['flow.json: "${role}" is the older way to write the type role; write "${role:type}" once manifest.json\'s min_app_version is an app that reads it and, in a $ref path, once the server does too'])

    def test_a_group_naming_nothing_fails(self):
        for text in ["${group}", "${group:}", "${ GROUP : ,x}"]:
            with self.subTest(text=text):
                self.assertEqual(lint_texts(text), ([f'flow.json: "{text}" names no variable'], []))

    def test_a_bare_role_in_a_condition_is_shown_its_new_form(self):
        for name, written in [("role", "${role:type}"), ("role:", "${role:type}"), ("role:type", "${role:type}"), ("Role : Type", "${role:type}"), ("role:hospital", "${group:hospital}"), ("role:hospital, uva", "${group:hospital,uva}"), ("global:x", "${global:x}")]:
            with self.subTest(name=name):
                warnings = lint.lint_conditions("page.json", conditions_page([name, "=", "a"]))
                self.assertEqual(len(warnings), 1, warnings)
                self.assertIn(f'a condition names the variable "{name}" bare; write "{written}" and set', warnings[0])

    def test_a_ref_path_names_role_type_and_group_as_written(self):
        # Once azure-iac #417 is deployed, the server maps the names in "variables" to a participant's roles.
        files = {
            "protocol.json": {"home": {"type": "ref", "path": "${role:type}/home.json"}, "site": {"type": "ref", "path": "sites/${group:site}.json"}},
            "admin/home.json": {"home": "admin"},
            "staff/home.json": {"home": "staff"},
            "sites/uva.json": {"site": "uva"},
            "sites/vcu.json": {"site": "vcu"},
        }
        with ProtocolDir(files) as src:
            self.assertEqual(lint.lint_files(src), ([], []))
            found, values, warnings = bundle.collect(src)
        names, resolved = bundle.resolve_all(found, values)
        self.assertEqual(warnings, [])
        self.assertEqual(names, ["group:site", "role:type"])
        self.assertEqual(sorted(resolved), ["uva|admin", "uva|staff", "vcu|admin", "vcu|staff"])
        self.assertEqual(json.loads(resolved["vcu|staff"]), {"home": {"home": "staff"}, "site": {"site": "vcu"}})

    def test_a_release_with_the_older_role_in_a_ref_path_bundles_with_a_warning(self):
        files = {"protocol.json": {"home": {"type": "ref", "path": "${role}/home.json"}}, "admin/home.json": {"home": "admin"}}
        with ProtocolDir(files) as src:
            linted = lint.lint_files(src)
            found, values, warnings = bundle.collect(src)
        names, resolved = bundle.resolve_all(found, values)
        self.assertEqual(names, ["role"])
        self.assertEqual(sorted(resolved), ["admin"])
        self.assertEqual(warnings, [])
        self.assertEqual(linted, ([], ['protocol.json: "${role}" is the older way to write the type role; write "${role:type}" once manifest.json\'s min_app_version is an app that reads it and, in a $ref path, once the server does too']))


if __name__ == "__main__":
    unittest.main()
